"""The sequential server loop and the process lifecycle.

`framing.py` decides whether a line is a frame. `session.py` decides whether a frame is a request
that may be served now. `dispatch.py` decides what that request means. This module is the process:
it reads frames from stdin, writes exactly one response frame per request to stdout, and stops --
cleanly on EOF, promptly on a signal, and without ever leaving half a frame on the wire.

It produces **no error code of its own**. Every frame it writes was built by one of the three layers
below it, which is what keeps the ten transport codes of
`docs/assessor-workbench-protocol.md` section 4.1 a closed set that no loop can quietly extend.

Four decisions carry weight here, because each is a place where the obvious loop is wrong in a way
that only shows against a real client on a real pipe:

**Stdout purity is enforced by taking stdout away, not by asking politely.** `main()` hands the
binary stdout to the one :class:`framing.FrameWriter` and then rebinds `sys.stdout` to `sys.stderr`
for the whole session, so a `print()` anywhere beneath -- in a service, in a library, in a
debugging line somebody forgot -- lands on stderr instead of corrupting the frame stream. Framing
rule 4 is thereby a property of the process's wiring rather than a convention every future
contributor has to remember. It is the reachable half of the rule: code holding a reference to the
original stream taken before this point could still write to it, and no arrangement short of closing
the descriptor prevents that.

**Termination is a gate, not a bare handler.** A handler that raised immediately could raise
*between* the bytes of a frame and the flush that ends it, which is precisely the partial frame the
contract forbids; a handler that only set a flag would never be noticed at all, because PEP 475
resumes the interrupted `read()` and the server spends its whole life blocked in one.
:class:`TerminationGate` does both: it raises at once when nothing is in flight -- the common case,
blocked on stdin -- and defers to the end of the frame when one is being written.
:class:`Terminated` derives from `BaseException` for the same reason `KeyboardInterrupt` does: the
dispatcher's `except Exception` boundary must not turn a signal into an `internal-error` response
and carry on serving.

**A fault in the loop answers rather than kills.** A malformed frame, an unknown method and a
service that raises are all ordinary events the session survives (section 6). So is an unanticipated
exception escaping `session.accept` or a response this server cannot serialize: both are answered
with `internal-error`, their tracebacks written to stderr. A server that died on one bad frame would
make every client implement reconnection to work around a defect in this file.

**`main()` returns its exit code rather than exiting.** The whole lifecycle is then testable in
process, exactly as `cli/main.py` is, and the console script's generated wrapper is what turns the
return value into `sys.exit(...)`. Exit codes: 0 after a clean EOF, 2 for a usage error, 3 for an
unrecoverable fault, and 128 + *signum* when a signal ended the session -- the shell's own
convention, so `143` reads as SIGTERM without a lookup table.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from typing import Any, BinaryIO, Iterator, Optional, Sequence, TextIO, cast

from tools.assessment.workbench.protocol import dispatch, framing, session

#: A clean end of session: EOF on stdin, every frame read answered.
EXIT_SUCCESS = 0

#: The process was invoked wrongly. `xavet-service` takes no arguments in v1: the transport is
#: stdin/stdout and there is nothing to configure. Mirrors the CLI's own usage code, so the two front
#: ends do not disagree about what "you called me wrong" is worth.
EXIT_USAGE = 2

#: An unrecoverable fault -- stdout unavailable or already owned, or an exception that escaped the
#: loop's own guards. Mirrors the CLI's exit 3: a bug in this tool, surfaced rather than hidden
#: behind a code a caller might try to act on.
EXIT_FAULT = 3

#: The process's own standard descriptors. Named because `_neutralize_stream` only ever operates on
#: the real ones: a stream standing in for stdout or stderr in a test is not this process's pipe, and
#: pointing its descriptor somewhere else would be surgery on whatever else happens to hold it.
STDOUT_DESCRIPTOR = 1
STDERR_DESCRIPTOR = 2

#: Added to the signal number when a signal ends the session (`128 + SIGTERM` = 143). The shell's
#: convention, chosen over dying by the signal so that `main()` can keep returning an `int` and the
#: whole lifecycle stays testable in process.
EXIT_SIGNAL_BASE = 128

#: The signals that end a session. `SIGINT` is included so that an interactive `Ctrl-C` takes the
#: same deferred-until-the-frame-is-out path as `SIGTERM`; the default `KeyboardInterrupt` would be
#: raised at an arbitrary point instead.
TERMINATING_SIGNALS = (signal.SIGINT, signal.SIGTERM)

USAGE = (
    "usage: xavet-service\n"
    "the assessor workbench stdio protocol server: it takes no arguments and speaks NDJSON "
    "frames of the xavet/1 contract on stdin and stdout"
)


class Terminated(BaseException):
    """A termination signal, raised out of :class:`TerminationGate` at a point where no frame is
    half-written.

    A `BaseException` on purpose, and for the same reason `KeyboardInterrupt` is one: the
    dispatcher's `except Exception` is the boundary that turns an unanticipated failure into an
    `internal-error` response and keeps serving, which is exactly the wrong answer to "the operator
    asked this process to stop".
    """

    def __init__(self, signum: int) -> None:
        super().__init__(f"terminated by signal {signum}")
        self.signum = int(signum)


class TerminationGate:
    """Turns a signal into an exception at a safe point.

    Raising straight from the handler is what makes termination *prompt*: the server spends nearly
    all of its life blocked reading stdin, and PEP 475 retries an interrupted syscall unless the
    handler raises -- so a handler that merely set a flag would be noticed at the next frame, which
    on an idle session is never.

    Deferring while a frame is in flight is what makes termination *safe*: a signal arriving between
    the write and the flush that ends a frame would otherwise leave a partial line on the wire, and
    a partial line is not a frame the client can either parse or resynchronize past cleanly.

    The gate is a plain object rather than module state so that a test can drive it directly, and so
    that two servers in one process (which v1 does not create, but a test does) cannot terminate
    each other.
    """

    def __init__(self) -> None:
        self._signum: Optional[int] = None
        self._frames_in_flight = 0

    @property
    def requested(self) -> Optional[int]:
        """The signal that asked this session to stop, or `None`. First one wins: a second signal
        while a frame is being written does not change the answer the process exits with."""
        return self._signum

    def request(self, signum: int, _frame: Any = None) -> None:
        """The signal handler itself. Raises :class:`Terminated` unless a frame is being written,
        in which case the raise is deferred to the end of that frame."""
        if self._signum is None:
            self._signum = int(signum)
        if self._frames_in_flight == 0:
            raise Terminated(self._signum)

    @contextlib.contextmanager
    def frame_in_flight(self) -> Iterator[None]:
        """Mark the critical section around writing one frame.

        On the way out -- and only when the body did not raise, so a real failure is never masked by
        the termination -- a signal that arrived during the body is raised, with the frame already
        whole and flushed.
        """
        self._frames_in_flight += 1
        try:
            yield
        finally:
            self._frames_in_flight -= 1
        if self._signum is not None and self._frames_in_flight == 0:
            raise Terminated(self._signum)


@contextlib.contextmanager
def termination_handlers(
    gate: TerminationGate, signums: Sequence[int] = TERMINATING_SIGNALS
) -> Iterator[TerminationGate]:
    """Install `gate` as the handler for `signums` for the duration of a block, then restore.

    Restoring matters for the in-process case rather than for the console script: a test that ran a
    session must not leave the interpreter's `SIGINT` handling replaced for every test after it.
    """
    previous = [(signum, signal.getsignal(signum)) for signum in signums]
    for signum in signums:
        signal.signal(signum, gate.request)
    try:
        yield gate
    finally:
        for signum, handler in previous:
            signal.signal(signum, handler)


def _internal_error(payload: Any) -> dict[str, Any]:
    """The one frame this module falls back to, correlated where a usable id can still be found.

    Built from `dispatch`'s own constants rather than from a second spelling of them:
    `internal-error` means the same thing whether the exception escaped a service or this loop, and
    its message is a constant precisely so that no unaudited text reaches the wire.
    """
    identifier = session.usable_id(payload) if isinstance(payload, dict) else None
    return session.error_frame(identifier, dispatch.INTERNAL_ERROR, dispatch.INTERNAL_ERROR_MESSAGE)


def answer(
    outcome: framing.FrameOutcome,
    state: session.Session,
    dispatcher: dispatch.Dispatcher,
    log: TextIO,
) -> dict[str, Any]:
    """The one response frame owed for one thing read from stdin.

    Total by construction: a refusal from framing, a response from the session, a response from the
    dispatcher, or -- for an exception none of those anticipated -- `internal-error`. There is no
    path on which a frame arrives and nothing is owed, because v1 defines no notifications.
    """
    if outcome.error is not None:
        return state.refuse_frame(outcome.error)

    try:
        # Both outcomes carry exactly one of their two fields, and the other one is `None` here.
        judged = state.accept(cast(dict[str, Any], outcome.payload))
        if judged.response is not None:
            return judged.response
        return dispatcher.dispatch(cast(session.Call, judged.call))
    except Exception:  # noqa: BLE001 -- the loop's own boundary; a signal is not an Exception
        dispatch.log_traceback(log)
        return _internal_error(outcome.payload)


def _write_answer(
    writer: framing.FrameWriter,
    gate: TerminationGate,
    response: dict[str, Any],
    log: TextIO,
) -> None:
    """Write one response frame, whole, inside the termination gate.

    A response this server cannot serialize -- or one that will not fit in a frame -- is a defect in
    this server, not in the frame the client sent. `encode_frame` raises before a byte reaches the
    stream, so stdout is still pure and the client is owed an answer. It gets `internal-error`, whose
    only unbounded part is the id it echoes.

    Which is why there is a third attempt. The id is the client's, of any length the 16 MiB frame cap
    allows, and it is echoed into every answer -- so a request with an enormous id has an answer too
    large to write *whichever* answer it is. Dropping the id and writing the uncorrelated form is the
    last frame that cannot fail: it is built entirely from constants and is a fixed few dozen bytes.
    An uncorrelated `internal-error` is a poor answer; a session that died because a peer sent a big
    id would be a worse one, and §6.1 of `docs/assessor-workbench-protocol.md` already obliges a
    client to tolerate an uncorrelated frame. `_internal_error(None)` *is* that uncorrelated form --
    a payload that is not a dict yields no usable id -- so the last resort is the same builder as
    the tier above it rather than a second spelling of the one frame that must not be able to fail.
    """
    try:
        with gate.frame_in_flight():
            writer.write(response)
        return
    except framing.FrameError:
        dispatch.log_traceback(log)

    try:
        with gate.frame_in_flight():
            writer.write(_internal_error(response))
        return
    except framing.FrameError:
        dispatch.log_traceback(log)

    with gate.frame_in_flight():
        writer.write(_internal_error(None))


def serve(
    stdin: BinaryIO,
    stdout: BinaryIO,
    *,
    stderr: Optional[TextIO] = None,
    dispatcher: Optional[dispatch.Dispatcher] = None,
    gate: Optional[TerminationGate] = None,
) -> int:
    """Run one session to completion over `stdin`/`stdout` and return the process exit code.

    Sequential by construction (`docs/assessor-workbench-protocol.md` section 6): one frame is read,
    answered and flushed before the next is read. There is no executor, no in-flight registry and no
    shutdown drain, because a read-only surface with a single client needs none -- and an unused
    executor would be untested machinery in the middle of a frozen contract. The single
    :class:`framing.FrameWriter` is what a later concurrent server would serialize behind, so
    introducing concurrency stays an implementation change rather than a contract change.

    Streams are injected rather than reached for, so the whole loop is testable without a process;
    `main` is the only place `sys.stdin`/`sys.stdout` are named.
    """
    log = sys.stderr if stderr is None else stderr
    active = dispatch.Dispatcher(stderr=log) if dispatcher is None else dispatcher
    gate = TerminationGate() if gate is None else gate

    try:
        writer = framing.FrameWriter(stdout)
    except framing.StreamOwnershipError:
        # Framing rule 11, at the only moment it can be enforced: a second owner of this stream
        # would interleave bytes with the first, and no frame written afterwards would be
        # trustworthy.
        dispatch.log_traceback(log)
        return EXIT_FAULT

    try:
        with writer:
            state = session.Session(active.methods)
            for outcome in framing.read_frames(stdin, log=log):
                _write_answer(writer, gate, answer(outcome, state, active, log), log)
    except Terminated as terminated:
        return EXIT_SIGNAL_BASE + terminated.signum

    return EXIT_SUCCESS


def _binary_stream(stream: Any, name: str) -> BinaryIO:
    """The byte stream behind one of the interpreter's standard streams.

    The protocol is a byte contract -- exact UTF-8, an exact terminator, an exact size cap measured
    in bytes -- so it is spoken through `sys.stdin.buffer`/`sys.stdout.buffer` rather than through
    the text wrappers, whose encoding and newline translation are the platform's business and not
    this contract's.
    """
    buffer = getattr(stream, "buffer", None)
    if buffer is None:
        raise RuntimeError(
            f"{name} has no binary buffer; the xavet/1 protocol is a byte contract and cannot be "
            f"spoken through a text stream"
        )
    return buffer


def _neutralize_stream(stream: Any, descriptor: int) -> None:
    """Leave `stream` in a state interpreter shutdown cannot fail on, so the exit code survives it.

    A peer that closes the read end of a pipe is the likeliest I/O failure this process has, and it
    does not merely fail one write: the bytes stay in the stream's buffer, CPython flushes that
    buffer while finalizing, the flush raises `BrokenPipeError` again, and `Py_FinalizeEx` reports
    the failure by *replacing* the status this function's caller returned with **120**. That code is
    not in section 6.2's table at all, and which of 3 and 120 a peer sees would depend on whether
    anything happened to be in flight -- so a process manager's restart policy would be keyed on a
    coin toss.

    Emptying the doomed buffer here is what keeps the answer 3. The flush is retried once against the
    null device, because those bytes are a frame or a traceback nobody is left to read, and where
    they go matters far less than that the process exits with the status `main` decided on.

    **Both** standard streams get this treatment, and `descriptor` is which one is being cleaned.
    Stdout alone is not enough: the normal way a peer dies is a parent process exiting, which closes
    both ends at once, and stderr is line-buffered on a pipe -- so a single unflushed diagnostic line
    reaches finalization and produces the same 120 that stdout's frame would have. Only the real
    descriptor is redirected: a stand-in stream is somebody else's, and this is a last act before
    exit, so a failure here is swallowed rather than logged into a stream that may be just as gone.
    """
    flush = getattr(stream, "flush", None)
    if flush is None:
        return
    try:
        flush()
        return
    except Exception:  # noqa: BLE001 -- the write already failed; this is the cleanup after it
        pass

    with contextlib.suppress(Exception):
        if stream.fileno() != descriptor:
            return
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, descriptor)
        finally:
            os.close(devnull)
        flush()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Serve one session on the interpreter's own stdin/stdout and return the exit code.

    Returns rather than exits, so the whole contract is testable in process; the installed console
    script's generated wrapper is what turns this into `sys.exit(...)`, exactly as it does for the
    `xavet` CLI.
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments:
        # Silently ignoring an argument would leave a mistyped invocation blocking on a stdin that is
        # never going to carry a frame, which reads as a hang rather than as the usage error it is.
        sys.stderr.write(f"{USAGE}\nunexpected argument(s): {' '.join(arguments)}\n")
        sys.stderr.flush()
        return EXIT_USAGE

    log = sys.stderr
    try:
        stdin = _binary_stream(sys.stdin, "stdin")
        stdout = _binary_stream(sys.stdout, "stdout")
    except Exception:  # noqa: BLE001 -- nothing has been written; report and refuse to start
        dispatch.log_traceback(log)
        return EXIT_FAULT

    gate = TerminationGate()
    replaced_stdout = sys.stdout
    # Framing rule 4, made structural: from here until the session ends, the only route to the real
    # stdout is the FrameWriter `serve` builds. Everything that prints goes to stderr instead.
    sys.stdout = log
    try:
        with termination_handlers(gate):
            return serve(stdin, stdout, stderr=log, gate=gate)
    except Terminated as terminated:
        # Only reachable for a signal delivered outside `serve` -- while the handlers are being
        # installed or removed. Answered identically, so the exit code does not depend on timing.
        return EXIT_SIGNAL_BASE + terminated.signum
    except KeyboardInterrupt:
        # The window before `termination_handlers` took over, and after it gave the default back.
        return EXIT_SIGNAL_BASE + int(signal.SIGINT)
    except Exception:  # noqa: BLE001 -- deliberate: exit 3 surfaces bugs instead of hiding them
        dispatch.log_traceback(log)
        return EXIT_FAULT
    finally:
        sys.stdout = replaced_stdout
        _neutralize_stream(replaced_stdout, STDOUT_DESCRIPTOR)
        _neutralize_stream(log, STDERR_DESCRIPTOR)


if __name__ == "__main__":  # pragma: no cover -- `python -m` convenience, mirrors the entry point
    sys.exit(main())
