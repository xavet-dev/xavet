"""The sequential server loop and the process lifecycle (M2Db-1).

Framing (task 3), the session (task 5) and the dispatcher (task 6) each have their own suite, and
each is tested in process against its own inputs. This suite is about the thing none of them can
demonstrate on its own: a **process** that reads frames from a real pipe, answers each one, and
stops -- cleanly on EOF, promptly on a signal, and without ever putting anything on stdout that is
not a whole frame.

Four properties are asserted throughout, because each is a way the loop can be wrong while every
layer beneath it is right:

* **Every byte on stdout is a frame.** Not "the frames are correct" but "there is nothing else":
  each assertion splits stdout on LF and requires every line to parse as an object *and* validate
  against the committed response envelope. A stray `print` in a service, a traceback, a progress
  message or a partial line all fail that, and none of them would fail a test that merely looked for
  the expected response.
* **The session survives everything the peer can do.** A malformed frame, an unknown method, invalid
  params and a service that raises are all answered and followed by the next request being served
  normally. The follow-up frame is the assertion that matters: an answer written just before the
  process dies looks identical without it.
* **One frame at a time, in order.** The service calls and the stream writes are recorded into a
  *single* event log, so "sequential" is asserted as an interleaving -- call, write, flush, call,
  write, flush -- rather than as the much weaker "the responses came back in order", which a
  concurrent server that happened to finish in order would also satisfy.
* **The real process, not a simulation of it.** The lifecycle cases spawn
  `python -m tools.assessment.workbench.protocol.server`; the injection cases spawn a `-c` script
  that patches one service attribute and then calls the real `server.main()`. Neither reimplements
  the loop, because a suite that drove its own loop would prove nothing about the one the TypeScript
  client will spawn in task 12.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any, Optional, Sequence

import pytest
from jsonschema import Draft202012Validator

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._protocol_fixtures import (
    ACTOR,
    REPO_ROOT,
    SCHEMAS_DIR,
    handshake,
    request,
)
from tools.assessment.tests._wheel_inventory import EXPECTED_PROTOCOL_MODULES, REQUIRED_MODULES
from tools.assessment.workbench import workspace
from tools.assessment.workbench.errors import Result
from tools.assessment.workbench.protocol import dispatch, framing, server, session

SERVER_MODULE = "tools.assessment.workbench.protocol.server"

#: Long enough that a stalled child fails the suite instead of hanging CI, short enough that the
#: failure arrives while somebody is still watching.
PROCESS_TIMEOUT_SECONDS = 60


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def wire(*payloads: dict[str, Any]) -> bytes:
    """Several request frames as the exact bytes a client would send."""
    return b"".join(framing.encode_frame(payload) for payload in payloads)


def decoded_frames(raw: bytes) -> list[dict[str, Any]]:
    """Every frame on a captured stdout, insisting the stream really is frames.

    The trailing-LF check is the one that catches a truncated final frame: `splitlines` would
    happily hand back a half-written object as if it were a line.
    """
    if not raw:
        return []
    assert raw.endswith(b"\n"), (
        "stdout must end with the terminator of its last frame; anything else is a partial frame "
        f"on the wire: {raw[-80:]!r}"
    )
    frames = []
    for line in raw.split(b"\n")[:-1]:
        payload = json.loads(line.decode("utf-8"))
        assert isinstance(payload, dict), f"a frame is a JSON object, not {type(payload).__name__}"
        frames.append(payload)
    return frames


def child_environment() -> dict[str, str]:
    """The child's environment, with this checkout on `PYTHONPATH`.

    Explicit rather than inherited so the test exercises *this* tree even when an older `xavet` is
    installed in the active environment -- which is exactly the situation an editable install and a
    wheel-install test can produce in the same session.
    """
    environment = dict(os.environ)
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        str(REPO_ROOT) if not existing else f"{REPO_ROOT}{os.pathsep}{existing}"
    )
    return environment


def run_server(
    stdin_bytes: bytes = b"", arguments: Sequence[str] = ()
) -> subprocess.CompletedProcess:
    """Run the real module to completion over a pipe and return the finished process."""
    return subprocess.run(
        [sys.executable, "-m", SERVER_MODULE, *arguments],
        input=stdin_bytes,
        capture_output=True,
        cwd=str(REPO_ROOT),
        env=child_environment(),
        timeout=PROCESS_TIMEOUT_SECONDS,
        check=False,
    )


def run_script(script: str, stdin_bytes: bytes = b"") -> subprocess.CompletedProcess:
    """Run a `-c` script that patches one thing and then calls the real `server.main()`."""
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        input=stdin_bytes,
        capture_output=True,
        cwd=str(REPO_ROOT),
        env=child_environment(),
        timeout=PROCESS_TIMEOUT_SECONDS,
        check=False,
    )


class RecordingStream(io.BytesIO):
    """A binary sink that appends every write and every flush to a shared event log.

    Shared with the service spies on purpose: "sequential" is a claim about the *interleaving* of
    service calls and stream writes, and two separate logs could not express it.
    """

    def __init__(self, log: list[tuple[str, Any]]) -> None:
        super().__init__()
        self._log = log

    def write(self, data: Any) -> int:  # type: ignore[override]
        self._log.append(("write", bytes(data)))
        return super().write(data)

    def flush(self) -> None:
        self._log.append(("flush", None))
        super().flush()


class ServiceSpy:
    """One M2Da service attribute, replaced: records the call and returns a successful `Result`."""

    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self._log = log

    def __call__(self, root: str) -> Result:
        self._log.append(("service", root))
        return Result.success({"root": root})


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    """A real, schema-valid workspace, so a method call reaches a real M2Da service."""
    return _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR)


def assert_frames(
    raw: bytes, validator: Draft202012Validator, expected_ids: Sequence[Optional[str]]
) -> list[dict[str, Any]]:
    """Every byte on stdout is a whole frame, validates against the envelope, and the answers came
    back correlated in the order the requests were sent."""
    frames = decoded_frames(raw)
    for frame in frames:
        validator.validate(frame)
        assert frame["protocol"] == session.PROTOCOL_TOKEN
    assert [frame["id"] for frame in frames] == list(expected_ids)
    return frames


# --------------------------------------------------------------------------
# The declared surface
# --------------------------------------------------------------------------


def test_the_server_module_is_declared_in_the_packaging_inventory():
    module = "tools/assessment/workbench/protocol/server.py"
    assert module in EXPECTED_PROTOCOL_MODULES
    assert module in REQUIRED_MODULES


def test_the_server_defines_no_transport_error_code_of_its_own():
    """The ten codes are a closed set within a major version, and the loop is the layer most able to
    extend it by accident -- it is the one place that answers a frame no other layer classified.

    It gets that answer from `dispatch`'s constants instead, so `internal-error` means one thing
    whether the exception escaped a service or the loop itself.
    """
    schema = json.loads((SCHEMAS_DIR / "protocol-error.schema.json").read_text(encoding="utf-8"))
    codes = set(schema["properties"]["code"]["enum"])

    assert (
        set(framing.WIRE_CODES_BY_REASON.values())
        | set(session.SESSION_ERROR_CODES)
        | set(dispatch.DISPATCH_ERROR_CODES)
        == codes
    )
    assert server._internal_error({"id": "3"})["error"]["code"] == dispatch.INTERNAL_ERROR
    assert (
        server._internal_error({"id": "3"})["error"]["message"] == dispatch.INTERNAL_ERROR_MESSAGE
    )


# --------------------------------------------------------------------------
# The real process: handshake, a method, and a clean EOF
# --------------------------------------------------------------------------


def test_the_server_process_handshakes_serves_a_method_and_exits_on_stdin_eof(
    workspace_root, response_validator
):
    """The lifecycle checkbox of task 7, end to end and through a real pipe.

    The method's answer is compared with the M2Da service called directly, in this same workspace:
    that is the parity claim, and it is what "the protocol adds no assessment logic" means in a form
    a test can fail.
    """
    direct = workspace.open_workspace(str(workspace_root)).to_json()

    finished = run_server(
        wire(handshake("1"), request("2", "workspace.show", {"root": str(workspace_root)}))
    )

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = assert_frames(finished.stdout, response_validator, ["1", "2"])
    assert frames[0]["result"]["protocol_version"] == session.PROTOCOL_VERSION
    assert set(dispatch.REGISTRY) <= set(frames[0]["result"]["methods"])
    assert session.SESSION_INITIALIZE not in frames[0]["result"]["methods"]
    assert frames[1]["result"] == direct


def test_an_immediately_closed_stdin_exits_zero_with_an_empty_stdout():
    """EOF before a single frame is a complete, valid session: a client that connected and changed
    its mind is not a fault, and answering it with anything would be inventing a frame nobody asked
    for."""
    finished = run_server(b"")

    assert finished.returncode == server.EXIT_SUCCESS
    assert finished.stdout == b""


def test_an_unterminated_tail_at_eof_is_discarded_with_no_response(response_validator):
    """Framing rule 9 as a process property: the bytes are dropped, the fact is logged to stderr,
    and the session still exits 0. The handshake before it is what proves the reader got that far."""
    finished = run_server(wire(handshake("1")) + b'{"protocol":"xavet/1","id":"2"')

    assert finished.returncode == server.EXIT_SUCCESS
    assert_frames(finished.stdout, response_validator, ["1"])
    assert "unterminated frame" in finished.stderr.decode("utf-8")


# --------------------------------------------------------------------------
# Stdout purity (framing rule 4)
# --------------------------------------------------------------------------


def test_nothing_but_frames_reaches_stdout_across_a_full_session(
    workspace_root, response_validator
):
    """One session carrying every class of answer the contract defines -- a handshake, a refused
    line, an unknown method, invalid params, a real service call -- and stdout carrying nothing but
    the five frames that answer them."""
    finished = run_server(
        wire(handshake("1"))
        + b"not a frame at all\n"
        + wire(
            request("2", "plan.freeze", {}),
            request("3", "workspace.show", {"root": 17}),
            request("4", "workspace.validate", {"root": str(workspace_root)}),
        )
    )

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = assert_frames(finished.stdout, response_validator, ["1", None, "2", "3", "4"])
    assert frames[1]["error"]["code"] == framing.FRAME_INVALID
    assert frames[2]["error"]["code"] == dispatch.METHOD_UNKNOWN
    assert frames[3]["error"]["code"] == session.PARAMS_INVALID
    assert "ok" in frames[4]["result"]


_NOISY_SERVICE_SCRIPT = r"""
    import sys

    from tools.assessment.workbench import workspace
    from tools.assessment.workbench.errors import Result
    from tools.assessment.workbench.protocol import server


    def noisy(root):
        print("a service printed a diagnostic")
        sys.stdout.write("and wrote to sys.stdout directly\n")
        sys.stdout.flush()
        return Result.success({"root": root})


    workspace.open_workspace = noisy
    sys.exit(server.main())
"""


def test_a_service_that_prints_cannot_corrupt_the_frame_stream(response_validator):
    """Framing rule 4 as wiring rather than as a convention: `main()` rebinds `sys.stdout` to
    stderr for the whole session, so the one route to the real stdout is the FrameWriter.

    A `print` in a service is not a hypothetical -- it is the single most likely way a future
    contributor breaks this contract, and it would break it silently: the client would see a line
    that is not JSON and answer `frame-invalid` to a server that never sent a frame.
    """
    finished = run_script(
        _NOISY_SERVICE_SCRIPT,
        wire(handshake("1"), request("2", "workspace.show", {"root": "/anywhere"})),
    )

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = assert_frames(finished.stdout, response_validator, ["1", "2"])
    assert frames[1]["result"]["data"] == {"root": "/anywhere"}

    stderr = finished.stderr.decode("utf-8")
    assert "a service printed a diagnostic" in stderr
    assert "and wrote to sys.stdout directly" in stderr


_RAISING_SERVICE_SCRIPT = r"""
    import sys

    from tools.assessment.workbench import workspace
    from tools.assessment.workbench.protocol import server


    def boom(root):
        raise RuntimeError("PRIVATE-DETAIL-THAT-MUST-NOT-REACH-THE-WIRE")


    workspace.open_workspace = boom
    sys.exit(server.main())
"""


def test_a_service_that_raises_is_answered_and_its_traceback_stays_on_stderr(
    workspace_root, response_validator
):
    """The "including when a method raises" half of the stdout-purity checkbox, plus the session's
    survival of it: the frame after the failure is served normally.

    The exception's own message is asserted **absent** from stdout. An unanticipated exception's
    text is unaudited output that may name a path or a fragment of the assessor's data, and a client
    is invited to log every frame it receives.
    """
    finished = run_script(
        _RAISING_SERVICE_SCRIPT,
        wire(
            handshake("1"),
            request("2", "workspace.show", {"root": str(workspace_root)}),
            request("3", "workspace.validate", {"root": str(workspace_root)}),
        ),
    )

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = assert_frames(finished.stdout, response_validator, ["1", "2", "3"])
    assert frames[1]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    assert "ok" in frames[2]["result"], "the session must survive a service that raised"

    assert b"PRIVATE-DETAIL-THAT-MUST-NOT-REACH-THE-WIRE" not in finished.stdout
    stderr = finished.stderr.decode("utf-8")
    assert "PRIVATE-DETAIL-THAT-MUST-NOT-REACH-THE-WIRE" in stderr
    assert "Traceback (most recent call last)" in stderr


# --------------------------------------------------------------------------
# The session survives a malformed frame
# --------------------------------------------------------------------------


def test_a_malformed_frame_is_answered_and_the_session_keeps_serving(
    workspace_root, response_validator
):
    """Section 6, point 3: the reader answers, resynchronizes past the next LF, and serves the next
    frame. The third response is the whole assertion -- the first two are identical whether the
    server recovered or died immediately afterwards."""
    finished = run_server(
        wire(handshake("1"))
        + b"\xff\xfe not utf-8 and not a frame\n"
        + wire(request("2", "workspace.validate", {"root": str(workspace_root)}))
    )

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = assert_frames(finished.stdout, response_validator, ["1", None, "2"])
    assert frames[1]["error"]["code"] == framing.FRAME_INVALID
    assert "ok" in frames[2]["result"]


def test_a_frame_nested_past_the_parsers_depth_is_answered_and_the_session_keeps_serving(
    workspace_root, response_validator
):
    """The same guarantee as above, for the one malformed line that used to end the process.

    A reader raises `RecursionError` -- a `RuntimeError`, not a `ValueError` -- for a line nested
    past `errors.MAX_NESTING_DEPTH`, so 40 kB of `[` (well inside framing rule 10's 16 MiB, and
    therefore a line this server is obliged to answer) escaped every handler between the parser and
    `main` and exited 3 with nothing on stdout at all. Asserted through a real process because the
    fault it replaced was a process-level one.
    """
    finished = run_server(
        wire(handshake("1"))
        + b"[" * 20_000
        + b"]" * 20_000
        + b"\n"
        + wire(request("2", "workspace.validate", {"root": str(workspace_root)}))
    )

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = assert_frames(finished.stdout, response_validator, ["1", None, "2"])
    assert frames[1]["error"]["code"] == framing.FRAME_INVALID
    assert "ok" in frames[2]["result"]


# --------------------------------------------------------------------------
# Strictly one frame at a time, in order
# --------------------------------------------------------------------------


def test_requests_are_answered_strictly_in_order_one_at_a_time(monkeypatch):
    """ "Sequential" asserted as an interleaving, not as an ordering.

    Service calls and stream writes land in one event log, so the claim under test is "read,
    dispatch, write, flush, then read the next" -- which a concurrent server that merely happened to
    finish in order would fail. The plain ordering assertion below is kept as well, because it is
    the property a client actually depends on.
    """
    log: list[tuple[str, Any]] = []
    monkeypatch.setattr(workspace, "open_workspace", ServiceSpy(log))
    stdout = RecordingStream(log)

    exit_code = server.serve(
        io.BytesIO(
            wire(
                handshake("1"),
                request("2", "workspace.show", {"root": "/a"}),
                request("3", "workspace.show", {"root": "/b"}),
                request("4", "workspace.show", {"root": "/c"}),
            )
        ),
        stdout,
        stderr=io.StringIO(),
    )

    assert exit_code == server.EXIT_SUCCESS
    assert [kind for kind, _ in log] == [
        "write",
        "flush",
        "service",
        "write",
        "flush",
        "service",
        "write",
        "flush",
        "service",
        "write",
        "flush",
    ]
    assert [value for kind, value in log if kind == "service"] == ["/a", "/b", "/c"]
    assert [frame["id"] for frame in decoded_frames(stdout.getvalue())] == ["1", "2", "3", "4"]


# --------------------------------------------------------------------------
# Exit codes
# --------------------------------------------------------------------------


def test_a_second_owner_of_stdout_is_an_unrecoverable_startup_fault():
    """Framing rule 11 at the only moment it can be enforced. A second writer on one stream would
    interleave bytes with the first, so no frame written afterwards would be trustworthy -- the
    server refuses to start rather than serving a stream it does not own."""
    stream = io.BytesIO()
    log = io.StringIO()

    with framing.FrameWriter(stream):
        exit_code = server.serve(io.BytesIO(wire(handshake("1"))), stream, stderr=log)

    assert exit_code == server.EXIT_FAULT
    assert exit_code != server.EXIT_SUCCESS
    assert stream.getvalue() == b"", "a server that could not start must write nothing"
    assert "StreamOwnershipError" in log.getvalue()


_UNUSABLE_STDOUT_SCRIPT = r"""
    import io
    import sys

    from tools.assessment.workbench.protocol import server

    # A text-only stdout: the protocol is a byte contract, so there is nothing to speak it through.
    sys.stdout = io.StringIO()
    sys.exit(server.main())
"""


def test_a_stdout_with_no_binary_buffer_exits_non_zero_without_writing_a_frame():
    finished = run_script(_UNUSABLE_STDOUT_SCRIPT, wire(handshake("1")))

    assert finished.returncode == server.EXIT_FAULT
    assert finished.stdout == b""
    assert "byte contract" in finished.stderr.decode("utf-8")


def test_a_peer_that_closes_the_stdout_pipe_exits_with_the_documented_fault_code():
    """Section 6.2's exit-3 row names this case by hand: "an I/O failure writing a frame (a peer that
    closed the pipe reaches the server this way)". It is the likeliest I/O failure the process has,
    and it is the one M2Db-2's process manager will meet first.

    Left alone it is *not* 3. The refused frame stays in stdout's buffer, CPython flushes it while
    finalizing, the flush raises `BrokenPipeError` again and `Py_FinalizeEx` replaces the status with
    120 -- a code the table does not define, and one that appears only when a frame happened to be in
    flight. Which is why this case is asserted through a real process: nothing below `main` can
    observe a status the interpreter rewrites after `main` has returned.
    """
    process = subprocess.Popen(
        [sys.executable, "-m", SERVER_MODULE],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(REPO_ROOT),
        env=child_environment(),
    )
    try:
        assert (
            process.stdout is not None and process.stdin is not None and process.stderr is not None
        )
        process.stdout.close()  # the peer is gone before its first answer is written
        process.stdin.write(wire(handshake("1")))
        process.stdin.close()
        # `wait` before reading, rather than `communicate`: the read end of stdout is deliberately
        # gone, and the traceback on stderr is far short of a pipe buffer, so neither can deadlock.
        returncode = process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
        errors = process.stderr.read()
    finally:
        if (
            process.poll() is None
        ):  # pragma: no cover -- only on a hang the timeout already reported
            process.kill()
            process.wait()
        for handle in (process.stdin, process.stderr):
            if handle is not None and not handle.closed:
                handle.close()

    assert returncode == server.EXIT_FAULT
    assert returncode != 120, "interpreter shutdown must not rewrite the exit status"
    assert "BrokenPipeError" in errors.decode("utf-8"), "and the fault is reported on stderr"


def test_a_peer_that_closes_both_pipes_still_exits_with_the_documented_fault_code():
    """The case above closes stdout alone, which is the *unusual* shape of this failure.

    A peer normally dies by exiting, and an exiting process closes both pipe ends at once. Then the
    frame write raises `BrokenPipeError`, the diagnostic that reports it cannot be written either,
    and -- before the fix this pins -- that second failure escaped `main` entirely: the status was no
    longer 3 but an unhandled exception, and stderr's own unflushed line then turned it into 120 at
    interpreter shutdown. Both halves are needed, which is why closing only stdout missed it.

    Nothing is asserted about the diagnostics: there is no reader left for either stream. What is
    asserted is the one thing a process manager acts on, and section 6.2 is the table it reads.
    """
    process = subprocess.Popen(
        [sys.executable, "-m", SERVER_MODULE],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(REPO_ROOT),
        env=child_environment(),
    )
    try:
        assert (
            process.stdout is not None and process.stdin is not None and process.stderr is not None
        )
        process.stdout.close()
        process.stderr.close()  # the whole peer is gone, not just its interest in frames
        with contextlib.suppress(BrokenPipeError):
            process.stdin.write(wire(handshake("1")))
            process.stdin.close()
        returncode = process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
    finally:
        if (
            process.poll() is None
        ):  # pragma: no cover -- only on a hang the timeout already reported
            process.kill()
            process.wait()
        if process.stdin is not None and not process.stdin.closed:
            process.stdin.close()

    assert returncode == server.EXIT_FAULT
    assert returncode != 120, "interpreter shutdown must not rewrite the exit status"


@pytest.mark.parametrize("arguments", [["--help"], ["/some/workspace"], ["--format", "json"]])
def test_any_argument_is_a_usage_error(arguments):
    """`xavet-service` takes none: the transport is stdin/stdout and there is nothing to configure.

    Ignoring an argument would leave a mistyped invocation blocking on a stdin that will never carry
    a frame, which reads as a hang rather than as the usage error it is.
    """
    finished = run_server(wire(handshake("1")), arguments)

    assert finished.returncode == server.EXIT_USAGE
    assert finished.stdout == b""
    assert "usage: xavet-service" in finished.stderr.decode("utf-8")


# --------------------------------------------------------------------------
# Signals
# --------------------------------------------------------------------------


def test_sigterm_ends_the_process_without_emitting_a_partial_frame(
    workspace_root, response_validator
):
    """The signal checkbox, against a live process blocked on stdin -- the state a service spends
    essentially all of its life in.

    Both halves matter. A flag-setting handler would never be noticed here, because PEP 475 resumes
    the interrupted read; and whatever the process did emit before dying must still be whole frames,
    which is what `decoded_frames` insists on.
    """
    child = subprocess.Popen(
        [sys.executable, "-m", SERVER_MODULE],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(REPO_ROOT),
        env=child_environment(),
    )
    try:
        child.stdin.write(wire(handshake("1")))
        child.stdin.flush()
        first = child.stdout.readline()
        assert first.endswith(b"\n"), "the handshake response must arrive as a whole frame"

        child.terminate()
        remaining, _ = child.communicate(timeout=PROCESS_TIMEOUT_SECONDS)
    finally:
        if child.poll() is None:  # pragma: no cover - only on a stuck child
            child.kill()
            child.communicate(timeout=PROCESS_TIMEOUT_SECONDS)

    assert child.returncode == server.EXIT_SIGNAL_BASE + int(signal.SIGTERM)
    assert_frames(first + remaining, response_validator, ["1"])


def test_termination_while_nothing_is_in_flight_is_raised_at_once():
    """The prompt half of the gate. Raising from the handler is what makes PEP 475 *not* resume the
    read the server is blocked in; a flag would be read at the next frame, which on an idle session
    is never."""
    gate = server.TerminationGate()

    with pytest.raises(server.Terminated) as raised:
        gate.request(signal.SIGTERM)

    assert raised.value.signum == int(signal.SIGTERM)
    assert gate.requested == int(signal.SIGTERM)


def test_termination_during_a_write_is_deferred_until_the_frame_is_whole():
    """The safe half of the gate, driven from inside a write.

    The stream signals itself part-way through the frame -- which is exactly when a signal is most
    damaging -- and the assertion is that the whole frame landed before `Terminated` surfaced.
    """
    gate = server.TerminationGate()
    payload = {"protocol": session.PROTOCOL_TOKEN, "id": "1", "result": {"ok": True}}
    expected = framing.encode_frame(payload)

    class SignallingStream(io.BytesIO):
        def write(self, data: Any) -> int:  # type: ignore[override]
            # One byte at a time, so the signal genuinely arrives mid-frame rather than between
            # frames: a stream is permitted to accept a short write, and a raw pipe does.
            written = super().write(bytes(data)[:1])
            if self.getbuffer().nbytes == 1:
                gate.request(signal.SIGTERM)
            return written

    stream = SignallingStream()
    with framing.FrameWriter(stream) as writer:
        with pytest.raises(server.Terminated):
            with gate.frame_in_flight():
                writer.write(payload)

    assert stream.getvalue() == expected


def test_a_failing_write_is_not_masked_by_a_pending_termination():
    """A real failure inside the gate must propagate as itself. A gate that raised `Terminated` from
    its `finally` would replace every mid-write fault with "we were asked to stop", and the fault
    that actually ended the session would never be reported."""
    gate = server.TerminationGate()

    with pytest.raises(ZeroDivisionError):
        with gate.frame_in_flight():
            gate.request(signal.SIGTERM)
            raise ZeroDivisionError("the write failed for its own reasons")

    assert gate.requested == int(signal.SIGTERM)


def test_the_termination_handlers_are_restored_when_the_session_ends():
    """In-process hygiene: a suite that ran a session must not leave the interpreter's own signal
    handling replaced for every test after it."""
    before = {signum: signal.getsignal(signum) for signum in server.TERMINATING_SIGNALS}
    gate = server.TerminationGate()

    with server.termination_handlers(gate):
        installed = {signum: signal.getsignal(signum) for signum in server.TERMINATING_SIGNALS}

    assert all(handler == gate.request for handler in installed.values())
    assert {signum: signal.getsignal(signum) for signum in server.TERMINATING_SIGNALS} == before


# --------------------------------------------------------------------------
# The loop's own backstop
# --------------------------------------------------------------------------


def test_an_exception_escaping_the_session_layer_is_answered_and_the_session_continues(
    monkeypatch, response_validator
):
    """The loop is the last boundary. A defect above the dispatcher -- a missing schema resource, a
    validator that blew up -- must still leave the client with one answer per request rather than
    with a silent EOF it has to guess the meaning of."""
    calls = {"count": 0}
    real_accept = session.Session.accept

    def flaky(self, payload):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("PRIVATE-DETAIL-THAT-MUST-NOT-REACH-THE-WIRE")
        return real_accept(self, payload)

    monkeypatch.setattr(session.Session, "accept", flaky)
    stdout = io.BytesIO()
    log = io.StringIO()

    exit_code = server.serve(
        io.BytesIO(
            wire(
                handshake("1"),
                request("2", "workspace.show", {"root": "/a"}),
                request("3", "plan.freeze", {}),
            )
        ),
        stdout,
        stderr=log,
    )

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, ["1", "2", "3"])
    assert frames[1]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    assert frames[2]["error"]["code"] == dispatch.METHOD_UNKNOWN
    assert "PRIVATE-DETAIL-THAT-MUST-NOT-REACH-THE-WIRE" not in stdout.getvalue().decode("utf-8")
    assert "PRIVATE-DETAIL-THAT-MUST-NOT-REACH-THE-WIRE" in log.getvalue()


class UnserializableDispatcher:
    """A dispatcher returning a response no JSON encoder can produce -- a defect in this server, and
    one the client is still owed an answer for."""

    methods = ("workspace.show",)

    def dispatch(self, call: session.Call) -> dict[str, Any]:
        return session.result_frame(call.id, {"ok": True, "data": object(), "issues": []})


def test_a_response_this_server_cannot_serialize_is_answered_as_internal_error(
    response_validator,
):
    """`encode_frame` raises before a byte reaches the stream, so stdout is still pure -- and the
    request is answered with the one frame that is built entirely from constants and therefore
    cannot fail the same way."""
    stdout = io.BytesIO()
    log = io.StringIO()

    exit_code = server.serve(
        io.BytesIO(wire(handshake("1"), request("2", "workspace.show", {"root": "/a"}))),
        stdout,
        stderr=log,
        dispatcher=UnserializableDispatcher(),
    )

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, ["1", "2"])
    assert frames[1]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    assert "FrameError" in log.getvalue()


class OversizedDispatcher:
    """A dispatcher whose answer is a legitimate `Result` that simply will not fit in a frame.

    Not a hypothetical: `plan.show` carries whole generated documents, which is why the e2e suite
    raises Node's own buffer ceiling to 64 MiB for the CLI it compares against.
    """

    methods = ("plan.show",)

    def dispatch(self, call: session.Call) -> dict[str, Any]:
        return session.result_frame(
            call.id,
            {"ok": True, "data": {"pad": "x" * framing.MAX_FRAME_BYTES}, "issues": []},
        )


def test_a_response_past_the_frame_size_cap_is_answered_as_internal_error(response_validator):
    """Framing rule 10 is symmetric, and the write side is where it protects the *client*.

    A response above the cap is one a conformant reader must discard: the request would never be
    answered, and the client would report an uncorrelated `frame-too-large` about a frame it could
    not read. Refused by the encoder instead, the client gets the small correlated `internal-error`
    it is owed and the session keeps serving.
    """
    stdout = io.BytesIO()
    log = io.StringIO()

    exit_code = server.serve(
        io.BytesIO(wire(handshake("1"), request("2", "plan.show", {"root": "/a"}))),
        stdout,
        stderr=log,
        dispatcher=OversizedDispatcher(),
    )

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, ["1", "2"])
    assert frames[1]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    assert framing.REASON_FRAME_TOO_LARGE in log.getvalue()
    assert len(stdout.getvalue()) < framing.MAX_FRAME_BYTES


class UnencodableResultDispatcher:
    """A dispatcher whose `Result` carries a string with no UTF-8 encoding.

    Not hypothetical either: a filename decoded with `surrogateescape` is exactly this, and it
    reaches `Result.data` through any service that reports a path it read from the filesystem.
    """

    methods = ("workspace.show",)

    def dispatch(self, call: session.Call) -> dict[str, Any]:
        return session.result_frame(
            call.id, {"ok": True, "data": {"path": "/srv/ws/caf\udce9.md"}, "issues": []}
        )


def test_a_result_carrying_an_unencodable_string_is_answered_as_internal_error(response_validator):
    """The id is clean here, so the *second* tier is the one that answers: a correlated
    `internal-error` built from constants. Before the encoder classified this failure it was a
    `UnicodeEncodeError` escaping `_write_answer` entirely, and the process died mid-session with
    the client still waiting."""
    stdout = io.BytesIO()
    log = io.StringIO()

    exit_code = server.serve(
        io.BytesIO(wire(handshake("1"), request("2", "workspace.show", {"root": "/a"}))),
        stdout,
        stderr=log,
        dispatcher=UnencodableResultDispatcher(),
    )

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, ["1", "2"])
    assert frames[1]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    assert framing.REASON_NOT_A_JSON_TREE in log.getvalue()


class DeeplyNestedResultDispatcher:
    """A dispatcher whose `Result` nests deeper than the JSON encoder can recurse.

    No v1 service can produce this -- every `Result.data` on the read-only surface is parsed by
    `json.loads` or `yaml.safe_load`, both of which give up first -- so this stands in for the
    service that *builds* a tree instead of parsing one, which is what the mutating methods will do.
    """

    methods = ("workspace.show",)

    def dispatch(self, call: session.Call) -> dict[str, Any]:
        deep: dict[str, Any] = {}
        node = deep
        for _ in range(20_000):
            child: dict[str, Any] = {}
            node["a"] = child
            node = child
        return session.result_frame(call.id, {"ok": True, "data": deep, "issues": []})


def test_a_result_nested_past_the_encoder_is_answered_as_internal_error(response_validator):
    """The write-side mirror of the reader's deep-nesting refusal, through the real loop.

    `json.dumps` raises `RecursionError` -- a `RuntimeError`, not a `FrameError` -- so before the
    encoder classified it, this escaped `_write_answer`, `serve` and `main` into exit 3: the request
    unanswered and the session dead. Classified, it is the second tier's ordinary business, and the
    frame after it is still served.
    """
    stdout = io.BytesIO()
    log = io.StringIO()

    exit_code = server.serve(
        io.BytesIO(
            wire(
                handshake("1"),
                request("2", "workspace.show", {"root": "/a"}),
                request("3", "scope.show", {"root": "/a"}),
            )
        ),
        stdout,
        stderr=log,
        dispatcher=DeeplyNestedResultDispatcher(),
    )

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, ["1", "2", "3"])
    assert frames[1]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    assert framing.REASON_NOT_A_JSON_TREE in log.getvalue()
    # The half that was actually broken: the session kept serving after the defect.
    assert "error" in frames[2] or "result" in frames[2]


def test_an_answer_whose_id_cannot_be_echoed_is_uncorrelated_rather_than_fatal(response_validator):
    """The one input for which *every* answer is too large: an id near the cap.

    The id is the client's, of any length the request cap allows, and it is echoed into whatever the
    answer turns out to be -- so a legal request can have an illegal response, and the fallback that
    replaces it has the same problem. The last resort drops the id: an uncorrelated `internal-error`
    is a poor answer, and a session that died because a peer sent a big id would be a worse one
    (§6.1 already obliges a client to tolerate an uncorrelated frame). Asserted through the real loop,
    because "the session survives it" is the half a unit test of the writer cannot show.
    """
    enormous = "9" * (framing.MAX_FRAME_BYTES - 100)
    hostile = request(enormous, "scope.show", {"root": "/a"})
    assert len(framing.encode_frame(hostile)) - 1 <= framing.MAX_FRAME_BYTES, (
        "the request itself must be legal, or this would be an ordinary `frame-too-large`"
    )
    stdout = io.BytesIO()
    log = io.StringIO()

    exit_code = server.serve(io.BytesIO(wire(hostile, handshake("1"))), stdout, stderr=log)

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, [None, "1"])
    assert frames[0]["error"] == {
        "code": dispatch.INTERNAL_ERROR,
        "message": dispatch.INTERNAL_ERROR_MESSAGE,
    }
    # And the session kept serving: the handshake behind it was answered normally.
    assert frames[1]["result"]["protocol_version"] == session.PROTOCOL_VERSION
    assert framing.REASON_FRAME_TOO_LARGE in log.getvalue()


def test_an_id_a_frame_cannot_carry_is_refused_rather_than_fatal(response_validator):
    """A conformant frame the server used to die on, driven through the real loop and a real process.

    `"\\udcff"` is a legal JSON escape: the bytes are valid UTF-8, the JSON is well-formed, the
    envelope validates, and the `id` is a non-empty string -- so the frame reached the point where
    its id is echoed into every possible answer, and the echo raised `UnicodeEncodeError`. That is
    not a `FrameError`, so it escaped the writer's fallback, `serve()` and the loop, and killed the
    process with exit 3 and *no* response written -- against §1 point 1 (one response per frame),
    §6 point 3 (a bad frame does not end the session), and the whole point of the fallback. The
    request is now answered `request-invalid` and the session serves the next frame.
    """
    hostile = json.dumps(request("\udcff", "workspace.show", {"root": "/x"}))
    assert "\\udcff" in hostile, "the wire bytes are ASCII: the surrogate travels as a JSON escape"
    stdin = hostile.encode("ascii") + b"\n" + framing.encode_frame(handshake("2"))

    stdout = io.BytesIO()
    log = io.StringIO()
    exit_code = server.serve(io.BytesIO(stdin), stdout, stderr=log)

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, [None, "2"])
    assert frames[0]["error"]["code"] == session.REQUEST_INVALID
    assert frames[1]["result"]["protocol_version"] == session.PROTOCOL_VERSION


def test_the_installed_module_survives_an_id_a_frame_cannot_carry():
    """The same input through a real process, because "exit 3 with nothing written" is exactly what
    an in-process test of the loop would have reported as a passing `serve()` had the exception been
    raised one frame later."""
    hostile = json.dumps(request("\udcff", "workspace.show", {"root": "/x"}))
    finished = run_server(hostile.encode("ascii") + b"\n" + framing.encode_frame(handshake("2")))

    assert finished.returncode == server.EXIT_SUCCESS, finished.stderr.decode("utf-8")
    frames = decoded_frames(finished.stdout)
    assert [frame["id"] for frame in frames] == [None, "2"]
    assert frames[0]["error"]["code"] == session.REQUEST_INVALID


def test_a_refusal_from_the_dispatcher_still_spends_the_id_it_was_answered_under(
    response_validator,
):
    """Section 4.2's precedence, driven through the whole stack rather than through one layer.

    The id registry is step 5; `method-unknown` and `params-invalid` are steps 6 and 7. So both are
    answered under an id the session already considers spent, and a client that corrected its
    request and re-sent it under the same id is told `id-duplicate`. The frozen document used to
    claim the opposite without qualification; the behaviour is the one `id-duplicate` ("reused
    anywhere in this session") requires, so the document was corrected rather than the server.
    """
    stdout = io.BytesIO()

    exit_code = server.serve(
        io.BytesIO(
            wire(
                handshake("1"),
                request("2", "plan.freeze", {}),
                request("2", "scope.show", {"root": "/a"}),
                request("3", "scope.show", {}),
                request("3", "scope.show", {"root": "/a"}),
            )
        ),
        stdout,
        stderr=io.StringIO(),
    )

    assert exit_code == server.EXIT_SUCCESS
    frames = assert_frames(stdout.getvalue(), response_validator, ["1", "2", "2", "3", "3"])
    assert [frame["error"]["code"] for frame in frames[1:]] == [
        dispatch.METHOD_UNKNOWN,
        session.ID_DUPLICATE,
        dispatch.PARAMS_INVALID,
        session.ID_DUPLICATE,
    ]


# --------------------------------------------------------------------------
# `main()` in process -- the branches no subprocess case can reach
# --------------------------------------------------------------------------


class StandardStream:
    """A stand-in for `sys.stdin`/`sys.stdout`: an object carrying the binary buffer `main` reaches
    for, and nothing else. A bare `io.BytesIO` would not do -- `_binary_stream` asks for `.buffer`
    precisely because the interpreter's text wrappers are not the byte contract."""

    def __init__(self, data: bytes = b"") -> None:
        self.buffer = io.BytesIO(data)


def install_streams(monkeypatch) -> tuple[StandardStream, StandardStream, io.StringIO]:
    """Replace the interpreter's own streams, so `main()`'s exit codes and its cleanup can be
    asserted without a subprocess. Every case below is a branch a spawned process cannot reach: a
    subprocess can observe the exit code, never whether `sys.stdout` was put back.

    Called from the test body rather than from a fixture: pytest's own capture re-binds `sys.stdout`
    between setup and call, so a replacement installed during setup is gone by the time the test
    runs -- silently, and with the test still passing for the wrong reason.
    """
    stdin = StandardStream()
    stdout = StandardStream()
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    return stdin, stdout, stderr


def test_main_returns_stdout_to_the_interpreter_after_a_clean_session(monkeypatch):
    """Stdout purity is enforced by *taking stdout away* for the session, which makes putting it back
    part of the contract too: a `main()` returning with `sys.stdout` still pointing at stderr would
    silently redirect everything the process did afterwards."""
    _stdin, stdout, stderr = install_streams(monkeypatch)
    during: list[Any] = []

    def stub(_stdin, _stdout, **_kwargs) -> int:
        during.append(sys.stdout)
        return server.EXIT_SUCCESS

    monkeypatch.setattr(server, "serve", stub)

    assert server.main([]) == server.EXIT_SUCCESS
    assert during == [stderr], "the session runs with `print` pointed at stderr"
    assert sys.stdout is stdout, "and the real stdout is handed back when it ends"


@pytest.mark.parametrize(
    "raise_, expected",
    [
        (lambda: server.Terminated(signal.SIGTERM), server.EXIT_SIGNAL_BASE + int(signal.SIGTERM)),
        (lambda: server.Terminated(signal.SIGINT), server.EXIT_SIGNAL_BASE + int(signal.SIGINT)),
        (KeyboardInterrupt, server.EXIT_SIGNAL_BASE + int(signal.SIGINT)),
        (lambda: RuntimeError("a defect in this file"), server.EXIT_FAULT),
    ],
    ids=["terminated-sigterm", "terminated-sigint", "keyboard-interrupt", "unexpected-exception"],
)
def test_main_maps_a_fault_outside_the_loop_onto_its_exit_code(monkeypatch, raise_, expected):
    """`serve` catches `Terminated` itself, so `main`'s own arms fire only for a signal delivered
    while the handlers are being installed or removed -- a window a spawned process cannot be aimed
    at. 130 (`SIGINT`) is asserted nowhere else: only `SIGTERM` is ever delivered for real."""
    _stdin, stdout, stderr = install_streams(monkeypatch)

    def stub(_stdin, _stdout, **_kwargs) -> int:
        raise raise_()

    monkeypatch.setattr(server, "serve", stub)

    assert server.main([]) == expected
    assert sys.stdout is stdout, "every exit path hands the real stdout back"
    assert stdout.buffer.getvalue() == b"", "and none of them leaves a partial frame behind"
    if expected == server.EXIT_FAULT:
        assert "a defect in this file" in stderr.getvalue()


def test_a_diagnostic_that_cannot_be_delivered_does_not_replace_the_fault_it_reports():
    """`dispatch.log_traceback` runs while a fault is already being reported, and the usual reason it
    fails is that the same dead peer took stderr with it. Swallowing the `OSError` is what keeps the
    exit code the one `main` decided on -- but only `OSError`: a stream this package handed itself
    raising anything else is a defect, and hiding it here would hide the last diagnostic there is.

    One helper, asserted once: the dispatcher and the loop report the same fault through the same
    function, so this case covers both rather than covering one of two copies."""

    class Gone:
        def write(self, _text: str) -> int:
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self) -> None:  # pragma: no cover -- never reached; `write` raises first
            raise AssertionError("flush must not be reached")

    class Defective:
        def write(self, _text: str) -> int:
            raise TypeError("not a stream this module should have been handed")

        def flush(self) -> None:  # pragma: no cover -- never reached; `write` raises first
            raise AssertionError("flush must not be reached")

    try:
        raise RuntimeError("the fault actually being reported")
    except RuntimeError:
        dispatch.log_traceback(Gone())  # swallowed
        with pytest.raises(TypeError):
            dispatch.log_traceback(Defective())


@pytest.mark.parametrize(
    "descriptor", [server.STDOUT_DESCRIPTOR, server.STDERR_DESCRIPTOR], ids=["stdout", "stderr"]
)
def test_neutralizing_a_stream_never_raises_and_never_touches_a_stand_in_descriptor(
    monkeypatch, descriptor
):
    """The cleanup runs in `main`'s `finally`, after the exit code is decided: a failure there would
    replace a meaningful status with an exception, which is the very thing it exists to prevent.

    And it redirects only the real descriptor it was asked about. A stream standing in for stdout or
    stderr belongs to whatever installed it, so its descriptor is not this function's to point
    elsewhere. Both standard streams are covered because a peer's death normally closes both pipes.
    """
    redirected: list[int] = []
    monkeypatch.setattr(server.os, "dup2", lambda source, target: redirected.append(target))

    class Doomed:
        def __init__(self, descriptor: int) -> None:
            self._descriptor = descriptor
            self.flushes = 0

        def flush(self) -> None:
            self.flushes += 1
            raise BrokenPipeError(32, "Broken pipe")

        def fileno(self) -> int:
            return self._descriptor

    stand_in = Doomed(9)
    server._neutralize_stream(stand_in, descriptor)
    assert stand_in.flushes == 1 and redirected == []

    server._neutralize_stream(Doomed(descriptor), descriptor)
    assert redirected == [descriptor]

    # A stream with no `flush` at all -- every `main` test installs one -- is left entirely alone.
    server._neutralize_stream(object(), descriptor)


def test_a_fallback_write_that_fails_too_is_not_swallowed():
    """`_write_answer`'s fallback is the last thing between a defect in this server and a client that
    is owed an answer. If the fallback cannot be written either, the stream itself is gone and there
    is nothing left to tell the peer -- so the failure must reach the caller rather than be logged
    and forgotten, or the loop would spend the rest of the session pretending to answer."""

    class BrokenStream(io.BytesIO):
        def write(self, data: Any) -> int:  # type: ignore[override]
            raise OSError("the pipe is gone")

    log = io.StringIO()
    with framing.FrameWriter(BrokenStream()) as writer:
        with pytest.raises(OSError):
            server._write_answer(
                writer,
                server.TerminationGate(),
                session.result_frame("1", {"ok": True, "data": {"pad": object()}, "issues": []}),
                log,
            )

    # The first refusal was still reported: a fault that reached the fallback is worth a traceback,
    # whatever became of the fallback itself.
    assert "FrameError" in log.getvalue()
