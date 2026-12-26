"""A deadline for a test of something that used to hang."""

from __future__ import annotations

import signal
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def bounded(seconds: int = 5) -> Iterator[None]:
    """Fail rather than hang if the block does not finish.

    `open()` on a FIFO with no writer never returns, and a read of `/dev/zero` never reaches EOF, so
    an unbounded test would hang the suite instead of reporting the defect. The alarm handler raises
    a `BaseException` that is deliberately **not** an `OSError`: `TimeoutError` is one, and an
    `except OSError` in the code under test would swallow it and report a clean refusal that never
    happened, which is exactly how this defect could be measured as fixed while still being there.
    """

    class Hung(BaseException):
        pass

    def alarm(signum, frame):
        raise Hung()

    previous = signal.signal(signal.SIGALRM, alarm)
    signal.alarm(seconds)
    try:
        yield
    except Hung:
        raise AssertionError(f"no answer within {seconds}s") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
