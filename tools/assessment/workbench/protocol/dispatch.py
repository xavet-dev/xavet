"""The method registry and the dispatch onto the M2Da application services.

Framing (`framing.py`) decides whether a line is a frame. `session.py` decides whether a frame is a
request that may be served now. This module decides *what* a request means -- and it is where the
last three of the ten transport error codes are produced: `method-unknown`, `params-invalid` for the
five service methods, and `internal-error`.

It adds **no assessment logic and no new application service**. Every method is a one-to-one call
onto a function that already shipped in M2Da, exactly as the `xavet` CLI verbs are.

Four decisions are worth stating, because each is a place where the obvious implementation quietly
forfeits something the contract depends on:

**The registry is data, and it is the only place a method name is matched.** `REGISTRY` maps a name
onto its params schema, its service, and its result schema (extensibility rule 2). Nothing else in
this server -- and in particular no envelope schema -- enumerates method names, which is what makes
"adding a method creates new files and modifies none of the existing ones" (rule 6) achievable rather
than merely intended. The capability list the handshake advertises is `Dispatcher.methods`, i.e.
these keys: one method surface, named once.

**A service is held as `(module, attribute)` and resolved at call time**, never captured as a
function object at import. That is M2Da's own convention -- "call the service through the module
attribute, never through a name imported from it" (`cli/scope_commands.py`) -- and it is what makes a
test spy on `scope_service.get_scope_view` actually be the function this dispatcher calls. A registry
holding bound functions would look identical and silently test a different program.

**Params reach the service as keyword arguments, with no per-method reshaping.** Each method's params
schema is closed (`unevaluatedProperties: false`) and names exactly the service's own argument names,
so `service(**call.params)` is total: there is no translation layer to drift, and adding a method
adds no code here beyond one registry row. A schema and a signature that disagreed would fail loudly
at the first call rather than silently mapping the wrong value.

**A `WorkbenchError` is converted with `as_result()`, never reported as `internal-error`.**
`cli/main.py:_invoke` already decided that this exception is a *reportable failure* about the
assessment rather than a crash, and the protocol reuses that decision instead of inventing a second,
contradictory one: an `internal-error` here would hide an ordinary refusal behind a transport fault
and tell a client to retry nothing. `internal-error` is reserved for what it says -- an exception
this server did not anticipate -- whose message is sanitized to a constant and whose traceback goes
to stderr, never onto the wire.
"""

from __future__ import annotations

import contextlib
import sys
import traceback
from dataclasses import dataclass
from types import MappingProxyType, ModuleType
from typing import Any, Callable, Mapping, Optional, TextIO

from tools.assessment.workbench import intake_service, plan_service, scope_service, workspace
from tools.assessment.workbench.errors import Result, WorkbenchError
from tools.assessment.workbench.protocol import session

#: No such method. Every one of the seven mutating methods M2Dc adds is answered with this in v1.0,
#: as is `plan.review` -- the CLI's overloaded name, deliberately not carried over, so the rename to
#: `plan.show` cannot silently half-land.
METHOD_UNKNOWN = "method-unknown"

#: Params that fail the method's own params schema. Spelled once, in `session.py`, because the same
#: code is produced there for `session.initialize`.
PARAMS_INVALID = session.PARAMS_INVALID

#: An exception this server did not anticipate. Never a `WorkbenchError`.
INTERNAL_ERROR = "internal-error"

#: Every code this layer can produce, so the closed set of the contract can be checked against the
#: closed set of the schema rather than against a reader's memory.
DISPATCH_ERROR_CODES: tuple[str, ...] = (METHOD_UNKNOWN, PARAMS_INVALID, INTERNAL_ERROR)

#: What an `internal-error` says on the wire. A constant rather than the exception's own text: the
#: message of an unanticipated exception is unaudited output that may name a filesystem path, an
#: internal identifier or a fragment of the assessor's data, and none of that belongs in a frame the
#: client is invited to log. The traceback is written to stderr, where the operator running the
#: process can read it and the protocol stream cannot be corrupted by it.
INTERNAL_ERROR_MESSAGE = (
    "the server failed to complete this request; its stderr carries the traceback"
)


def log_traceback(log: TextIO) -> None:
    """Write the current exception's traceback to `log`, flushed.

    Public, and shared with `server.py`, for the same reason `session.first_violation` is: the two
    layers report the same kind of fault, and two copies of this function would be two contracts for
    one operation -- as they were, until the hardening below reached only one of them.

    Flushed because stderr is a pipe here and therefore block-buffered: a diagnostic that arrives
    only at process exit is one nobody reads while the session is still failing.

    An `OSError` from the write is swallowed, and only that: the caller is already reporting a fault,
    and a diagnostic that cannot be delivered must not replace the exit code that fault decided on.
    The case is not hypothetical -- a parent process that exits closes **both** pipe ends at once, so
    the very failure being reported here (a `BrokenPipeError` writing a frame) is usually
    accompanied by a stderr that is just as gone. Letting the second failure escape turned exit 3
    into an unhandled exception, and then into 120 at interpreter shutdown. Nothing else is caught:
    a `TypeError` from a stream this package handed itself is a defect, not a dead peer.
    """
    with contextlib.suppress(OSError):
        log.write(traceback.format_exc())
        log.flush()


@dataclass(frozen=True)
class Method:
    """One registry row: a method name, its two schemas, and the service behind it.

    `module`/`function` rather than a callable, so the service is resolved through the module
    attribute at call time -- see this module's docstring. `params_schema`/`result_schema` are schema
    filename *stems*, resolved through `session.load_schema`, so a row naming a schema that does not
    exist is a `FileNotFoundError` a test catches rather than a validation that silently passes.
    """

    name: str
    params_schema: str
    module: ModuleType
    function: str
    result_schema: str

    @property
    def service(self) -> Callable[..., Result]:
        """The application-service function this method dispatches onto, looked up now."""
        return getattr(self.module, self.function)


#: The v1.0 method surface: five read-only methods, each onto exactly one M2Da service.
#:
#: `session.initialize` is deliberately absent. It dispatches onto no application service -- it is
#: about the connection rather than about an assessment -- and `session.py` answers it itself. Its
#: absence here is also why it is absent from the advertised capability list: a client cannot
#: discover the method it must already have called in order to discover anything.
#:
#: The seven mutating methods (`workspace.init`, `workspace.repair`, `intake.import-profile`,
#: `intake.import-reference`, `plan.build`, `plan.review.confirm`, `plan.freeze`) are M2Dc. They
#: arrive additively under `xavet/1` -- as new rows here and new schema files, with no edit to any
#: existing schema, to the envelope, or to this dispatcher's code.
REGISTRY: Mapping[str, Method] = MappingProxyType(
    {
        method.name: method
        for method in (
            Method(
                name="workspace.show",
                params_schema="method-workspace-show-params",
                module=workspace,
                function="open_workspace",
                result_schema="method-workspace-show-result",
            ),
            Method(
                name="workspace.validate",
                params_schema="method-workspace-validate-params",
                module=workspace,
                function="validate_workspace",
                result_schema="method-workspace-validate-result",
            ),
            Method(
                name="intake.show",
                params_schema="method-intake-show-params",
                module=intake_service,
                function="get_profile_view",
                result_schema="method-intake-show-result",
            ),
            Method(
                name="scope.show",
                params_schema="method-scope-show-params",
                module=scope_service,
                function="get_scope_view",
                result_schema="method-scope-show-result",
            ),
            Method(
                name="plan.show",
                params_schema="method-plan-show-params",
                module=plan_service,
                function="get_plan_review_view",
                result_schema="method-plan-show-result",
            ),
        )
    }
)


class Dispatcher:
    """Resolves one accepted request onto one service call, and returns the frame to write.

    Stateless with respect to the session: by the time a :class:`session.Call` reaches here, every
    session-level question -- version, handshake, id reuse -- has been answered. The registry is
    injectable so a test can dispatch a deliberately broken method without editing the real surface;
    the default is the real one.
    """

    def __init__(
        self,
        registry: Mapping[str, Method] = REGISTRY,
        *,
        stderr: Optional[TextIO] = None,
    ) -> None:
        self._registry = dict(registry)
        self._stderr = stderr

    @property
    def methods(self) -> tuple[str, ...]:
        """The capability list this dispatcher can serve -- its registry keys, nothing added."""
        return tuple(self._registry)

    @property
    def stderr(self) -> TextIO:
        """Where tracebacks go. Resolved per write rather than captured at construction, so a server
        that replaced `sys.stderr` after wiring its dispatcher still logs to the right place."""
        return self._stderr if self._stderr is not None else sys.stderr

    def dispatch(self, call: session.Call) -> dict[str, Any]:
        """Serve one call and return exactly one response frame -- a result or an error, never both.

        Never raises for anything the peer did: a server that answered one bad request by dying
        would make an unknown method fatal to a session the contract says survives it.
        """
        method = self._registry.get(call.method)
        if method is None:
            return session.error_frame(call.id, METHOD_UNKNOWN, f"no such method: {call.method}")

        violation = session.first_violation(method.params_schema, call.params)
        if violation is not None:
            return session.error_frame(call.id, PARAMS_INVALID, violation)

        try:
            result = method.service(**call.params)
            if not isinstance(result, Result):
                raise TypeError(
                    f"the service behind {method.name!r} returned {type(result).__name__}, "
                    f"expected a Result"
                )
        except WorkbenchError as exc:
            # The CLI's own decision (`cli/main.py:_invoke`), reused rather than re-litigated: an
            # expected failure, delivered in a *successful* frame carrying a failed `Result`.
            result = exc.as_result()
        except Exception:  # noqa: BLE001 -- the boundary this code exists to be
            log_traceback(self.stderr)
            return session.error_frame(call.id, INTERNAL_ERROR, INTERNAL_ERROR_MESSAGE)

        return session.result_frame(call.id, result.to_json())
