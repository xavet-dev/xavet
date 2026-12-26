/**
 * The `xavet/1` protocol client -- correlation, handshake, version check and capability check.
 *
 * `framing.ts` answers "is this line a frame?". This module answers "whose answer is it, and may
 * this call be made at all?" -- the client-side counterpart of the server's `session.py`, written
 * against the same normative document (`docs/assessor-workbench-protocol.md`) rather than against
 * the server's source. That is the whole point of paying for a second implementation: a contract
 * frozen without an independent consumer is a contract that is merely self-consistent.
 *
 * Six decisions are worth stating, because each is a place where the obvious implementation
 * quietly forfeits something the contract depends on.
 *
 * **This module knows no method names but `session.initialize`.** There is no built-in list of the
 * five read-only methods to check a call against, and no `enum` of them anywhere in this file. The
 * only authority on what may be called is the `methods` capability list the server sent
 * (extensibility rules 3-5), so an old client meeting a newer server *ignores* the capabilities it
 * does not recognize rather than rejecting them, and a new client meeting an older server is refused
 * locally rather than discovering the gap as a `method-unknown` round trip. A list spelled here
 * would be a second method registry -- the very thing `dispatch.py` exists to be the only one of --
 * and rule 6 would already be broken by the time the sixth method arrived.
 *
 * **`server_version` never decides anything.** It is recorded and exposed because a bug report needs
 * it, and it is read by nothing. Section 5 rule 5 is explicit that a version must never be used to
 * infer a method's existence: a backported method or a renumbered build would make that inference
 * wrong in both directions, silently.
 *
 * **The frame's `protocol` token is the only version gate.** A frame carrying anything but
 * `xavet/1` fails the *session*, not one request: the peer is not speaking this contract, and
 * continuing to send it methods would be sending them into the dark. The handshake's
 * `protocol_version` (`1.0`) is deliberately *not* a second gate -- its minor component moves when
 * methods are added additively, so gating on it would turn every compatible extension into a
 * breaking change, which is exactly backwards.
 *
 * **A refusal is a value only when the peer caused it.** A protocol `error` frame rejects the
 * request it correlates to; a service `Result` with `ok: false` *resolves* it, because section 4 is
 * emphatic that a refused assessment is a legitimate answer and not a transport fault. A client that
 * treated `ok: false` as a failure of the call would be a second, contradictory opinion about the
 * same event -- the same mistake reporting a `WorkbenchError` as `internal-error` would be on the
 * server side.
 *
 * **An uncorrelated frame is not fatal.** An error frame carrying `id: null` -- everything framing
 * refuses, and every envelope whose id was unusable -- belongs to no request, and a bad line from
 * the server is answered by resynchronizing past the next LF. Both are reported to
 * {@link ProtocolClientOptions.onUncorrelated} and the session continues, because the alternative is
 * a client that dies of a diagnostic.
 *
 * **Once the handshake frame is written, only a refusal leaves the session retryable, and only
 * once.** Every other request can be retried under a fresh id, and §6.1 says so.
 * `session.initialize` cannot: the server's state machine advances when it *reads* the frame, so a
 * retry is answered `handshake-duplicate` and a method is answered `handshake-required` -- two
 * moves, both refused. A client left merely uninitialized there would be a client whose only
 * remaining moves are refusals. The line is drawn at the write, at what came back, and at how many
 * times -- never at which code the refusal carried: a failure *before* the transport saw the frame
 * (a payload this client could not encode) is genuinely retryable, because the server never saw it;
 * the **first** `error` frame is retryable too, because §4.2's precedence means a refused handshake
 * never advanced the server; and *everything else* -- a deadline, a malformed handshake result, a
 * write the transport refused, and a **second** refusal, which is the answer of a peer whose state
 * the correction did not reach -- fails the session with {@link HandshakeFailedError} and names the
 * recovery: a new connection. Counting refusals is what keeps the retry bounded without this client
 * reading the server's `code`, which it is obliged (§6.1) to carry through rather than judge.
 *
 * The transport is a plain sink of bytes: this client neither spawns nor owns a process. Process
 * management is M2Db-2, and nothing here imports `vscode`.
 */

import {
  FrameError,
  FrameLog,
  FrameReader,
  JsonObject,
  JsonValue,
  encodeFrame,
  isPlainObject,
  loneSurrogateIndex,
} from "./framing";

/** The wire contract's major version, on every frame in both directions. */
export const PROTOCOL_TOKEN = "xavet/1";

/**
 * How long a request waits for its answer when the caller states no deadline of its own.
 *
 * Thirty seconds is not a measurement of anything -- it is the point past which "the server is
 * still working" stops being the likeliest explanation for silence. The five v1 methods are
 * read-only views of an on-disk workspace and answer in milliseconds; a peer that has said nothing
 * for thirty seconds owes a frame it is not going to send.
 */
export const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;

/**
 * The one method named in this file -- and the one method that is never in the capability list.
 *
 * It dispatches onto no application service and is about the connection rather than about an
 * assessment, so the server does not advertise it: a client cannot discover the method it must
 * already have called in order to discover anything.
 */
export const SESSION_INITIALIZE = "session.initialize";

/**
 * What a client that has negotiated nothing yet may call: nothing at all.
 *
 * Shared and frozen rather than a fresh `[]` per read, so that "before the handshake" answers the
 * capability question with the same immutable value the handshake will later answer it with.
 */
const NO_CAPABILITIES: readonly string[] = Object.freeze([]);

/**
 * Where this client's frames go.
 *
 * Deliberately one method and no lifecycle: a client that owned the stream would also own the
 * process behind it, and process management is M2Db-2. The owner wires the other direction by
 * feeding {@link ProtocolClient.receive} and {@link ProtocolClient.end} from the stream's `data`
 * and `end` events.
 */
export interface FrameTransport {
  /** Hand one encoded frame -- bytes ending in exactly one LF -- to the peer. */
  send(frame: Uint8Array): void;
}

/** The handshake's params, spelled as the wire spells them. */
export interface HandshakeParams {
  /** What this client is, for the server's stderr diagnostics. Never varies behavior. */
  readonly client: string;
  /** This client's own version, informational in exactly the way `server_version` is. */
  readonly client_version: string;
}

/**
 * What `session.initialize` answered, in the wire's own field names.
 *
 * Snake case in a TypeScript API looks foreign for about a second, and is right for longer than
 * that: one spelling of every contract field across both implementations means a reader comparing
 * this client to `docs/assessor-workbench-protocol.md` §2 is comparing identical words, and there is
 * no translation layer to drift.
 */
export interface HandshakeResult {
  /** Informational only. Read by nothing here; see this module's header. */
  readonly server_version: string;
  /** The full contract version, e.g. `1.0`. Its major always agrees with `xavet/1`. */
  readonly protocol_version: string;
  /** Every method this server accepts. The only authority on what may be called. */
  readonly methods: readonly string[];
}

/** The family every fault this client raises belongs to, so a consumer can catch it as one. */
export class ProtocolClientError extends Error {
  constructor(message: string) {
    super(message);
    this.name = new.target.name;
  }
}

/**
 * A transport fault the *server* reported: one `error` frame, verbatim.
 *
 * `code` is not validated against the closed set of `protocol-error.schema.json`. The set really is
 * closed within a major version, so an unrecognized code means the peer is defective -- and being
 * told the code it actually sent is strictly more useful for diagnosing that than being told this
 * client refused to look at it.
 */
export class ProtocolError extends ProtocolClientError {
  /** The machine-readable fault class, as the server spelled it. */
  readonly code: string;
  /** The server's sanitized explanation. */
  readonly detail: string;
  /** The request this fault answers, or `null` when the server could not determine one. */
  readonly id: string | null;

  constructor(code: string, detail: string, id: string | null) {
    super(`${code} (${id === null ? "uncorrelated" : `id ${id}`}): ${detail}`);
    this.code = code;
    this.detail = detail;
    this.id = id;
  }
}

/**
 * The peer sent a frame whose `protocol` is not `xavet/1`.
 *
 * Fatal to the session by design: an incompatible contract is a new major version, never a
 * reinterpretation of this one, so there is nothing to negotiate and no method worth attempting.
 */
export class IncompatibleProtocolError extends ProtocolClientError {
  /** What this client speaks. */
  readonly expected: string = PROTOCOL_TOKEN;
  /** What arrived instead -- `undefined` when the frame carried no `protocol` at all. */
  readonly received: JsonValue | undefined;

  constructor(received: JsonValue | undefined) {
    super(
      `the peer sent ${
        received === undefined ? "a frame with no `protocol`" : JSON.stringify(received)
      }, not ${JSON.stringify(PROTOCOL_TOKEN)}; an incompatible contract is a new major version, ` +
        "never a reinterpretation of this one",
    );
    this.received = received;
  }
}

/** A method call was attempted before `session.initialize` completed. Nothing was sent. */
export class HandshakeRequiredError extends ProtocolClientError {
  /** The method that was refused. */
  readonly method: string;

  constructor(method: string) {
    super(
      `${JSON.stringify(method)} was refused locally: send ${JSON.stringify(SESSION_INITIALIZE)} ` +
        "first, so there is a negotiated contract to be answered under",
    );
    this.method = method;
  }
}

/** `initialize()` was called on a session that has one already, or has one in flight. */
export class HandshakeStateError extends ProtocolClientError {}

/**
 * A method the server did not advertise. Refused **locally**, with nothing sent.
 *
 * Extensibility rule 5: a client checks for a capability before calling it. Sending it anyway would
 * work today -- the server answers `method-unknown` -- and would still be wrong, because it asserts
 * a method surface this client is in no position to know.
 */
export class MethodUnavailableError extends ProtocolClientError {
  readonly method: string;
  /** What the server did advertise, so the diagnostic names the gap rather than implying one. */
  readonly capabilities: readonly string[];

  constructor(method: string, capabilities: readonly string[]) {
    super(
      `${JSON.stringify(method)} is not in this server's capability list ` +
        `[${capabilities.map((name) => JSON.stringify(name)).join(", ")}]; a capability is checked ` +
        "before it is called, and never inferred from `server_version`",
    );
    this.method = method;
    this.capabilities = Object.freeze([...capabilities]);
  }
}

/**
 * A frame that reached this client structurally malformed: not exactly one of `result`/`error`, a
 * `result` that is not an object, an `error` that is not one, or a handshake result missing a field
 * the contract requires.
 *
 * Distinct from {@link FrameError}, which is about *bytes* that never became a frame at all.
 */
export class ResponseInvalidError extends ProtocolClientError {
  /** The request it would have answered, where one could be determined. */
  readonly id: string | null;

  constructor(detail: string, id: string | null) {
    super(`a response frame${id === null ? "" : ` (id ${JSON.stringify(id)})`} is malformed: ${detail}`);
    this.id = id;
  }
}

/** A well-formed response naming an id this client is not waiting on. */
export class UnmatchedResponseError extends ProtocolClientError {
  readonly id: string | null;

  constructor(id: string | null) {
    super(
      `a response arrived for ${
        id === null ? "no determinable id" : `id ${JSON.stringify(id)}`
      }, which this client is not waiting on`,
    );
    this.id = id;
  }
}

/** End of input reached, or reached already, with work outstanding or attempted. */
export class TransportClosedError extends ProtocolClientError {}

/**
 * A request that was sent and never answered within the deadline.
 *
 * v1 obliges the server to answer every frame it reads exactly once (§1 point 1), so this can only
 * mean a defective or wedged peer -- but "cannot happen" is not a lifecycle. Without a deadline the
 * only thing that ever settles such a request is end of input, which for a long-lived service
 * process is never: the caller waits forever and the fault is reported out of band, to a sink whose
 * default is a line on stderr.
 *
 * Which is why the deadline is **on by default** ({@link DEFAULT_REQUEST_TIMEOUT_MS}). An opt-in
 * guard against a hang is a guard every caller has to remember, and the caller that forgets is the
 * one that inherits the hang -- so the policy a caller owns is how *long* to wait, or whether to
 * wait forever, and both are stated by passing {@link ProtocolClientOptions.requestTimeoutMs}.
 */
export class RequestTimeoutError extends ProtocolClientError {
  /** The method that went unanswered. */
  readonly method: string;
  /** The id it was sent under. That id stays spent: §6's `id-duplicate` is session-wide. */
  readonly id: string;
  /** The deadline that expired, in milliseconds. */
  readonly timeoutMs: number;

  constructor(method: string, id: string, timeoutMs: number) {
    super(
      `${JSON.stringify(method)} (id ${JSON.stringify(id)}) went unanswered for ${timeoutMs}ms; ` +
        "v1 obliges exactly one response frame per request, so the peer is wedged or defective",
    );
    this.method = method;
    this.id = id;
    this.timeoutMs = timeoutMs;
  }
}

/**
 * `session.initialize` failed after its frame reached the transport, and this session is unusable.
 *
 * The handshake is the one request that cannot be retried on the connection it was sent over. The
 * server's state machine advances when it *reads* the frame, not when the client reads the answer,
 * so once the bytes are gone the peer may already consider this session negotiated -- and a second
 * `session.initialize` is `handshake-duplicate` (§4.1), which is terminal for the connection. A
 * client that merely stayed uninitialized would have exactly two moves left and both are refused: a
 * method call is `handshake-required` locally, a retry is `handshake-duplicate` on the wire.
 *
 * Two failures are deliberately *not* this fault, because in both the server demonstrably never
 * negotiated anything:
 *
 * * one that happened **before** the frame reached {@link FrameTransport.send} -- a payload this
 *   client could not encode -- since nothing was sent and so nothing can have advanced;
 * * the **first** `error` frame **refusing** the handshake, since §4.2's precedence decides every
 *   refusal at or before the step that would flip the server's `initialized` flag, so the corrected
 *   retry under a fresh id is served. That is the `params-invalid` recovery §4.2 exists to keep
 *   open -- and one correction is the whole of it. A *second* refusal is this fault: whatever the
 *   peer answered, it answered the retry the same way, so the correction did not reach the state
 *   that refused, and a third attempt would be the same move again. Bounding the retry by count is
 *   how that is concluded without this client inspecting the server's `code` -- §6.1 obliges it to
 *   carry an unrecognized code through, which it cannot do while also judging codes.
 *
 * Everything else that can go wrong after the write arrives here -- the deadline
 * ({@link HandshakeTimeoutError}), a handshake result that is not the shape §2 requires, a response
 * this client could read as neither a result nor a refusal, a transport that threw mid-write --
 * because none of them can tell the client whether the server read the frame. "Not refused" is the
 * test, not "not answered": a fault this client cannot classify is one it cannot conclude anything
 * from. Every later `initialize()` and every later `call()` then rejects with this fault, not one
 * further byte is written, and the caller is pointed at the only honest recovery -- a new
 * connection, which in M2Db-2 means a new process. The handshake answer that arrives afterwards is
 * an ordinary uncorrelated frame (§6.1) and is reported as one: adopting it would resurrect a
 * session whose caller has already been told it was lost, on a promise that has already rejected.
 */
export class HandshakeFailedError extends ProtocolClientError {
  /** The fault that ended it, kept whole rather than summarized: it is the diagnosis. */
  readonly reason: Error;

  constructor(reason: Error, message?: string) {
    super(
      message ??
        `${JSON.stringify(SESSION_INITIALIZE)} failed after its frame was written, and not by ` +
          `being refused -- ${reason.message}; the server may already hold this session ` +
          "negotiated, so a retry would be answered `handshake-duplicate` -- this session is " +
          "unusable and a new connection is the recovery",
    );
    this.reason = reason;
  }
}

/**
 * The {@link HandshakeFailedError} where nothing came back at all.
 *
 * A class of its own because it is the one the deadline produces, and a caller that wants to tell
 * "the server said something I could not read" from "the server said nothing" is asking a question
 * worth answering: only the second is a reason to suspect the process rather than the contract.
 */
export class HandshakeTimeoutError extends HandshakeFailedError {
  /** The id the handshake was sent under. Spent, like any other (§6). */
  readonly id: string;
  /** The deadline that expired, in milliseconds. */
  readonly timeoutMs: number;

  constructor(reason: RequestTimeoutError) {
    super(
      reason,
      `${JSON.stringify(SESSION_INITIALIZE)} (id ${JSON.stringify(reason.id)}) went unanswered ` +
        `for ${reason.timeoutMs}ms; the server may already hold this session negotiated, so a ` +
        "retry would be answered `handshake-duplicate` -- this session is unusable and a new " +
        "connection is the recovery",
    );
    this.id = reason.id;
    this.timeoutMs = reason.timeoutMs;
  }
}

/**
 * Everything that can reach {@link ProtocolClientOptions.onUncorrelated}.
 *
 * {@link IncompatibleProtocolError} is in the union because it ends the session, and a session that
 * ended with nothing outstanding has no promise left to carry the news.
 */
export type UncorrelatedFault =
  | FrameError
  | ProtocolError
  | ResponseInvalidError
  | UnmatchedResponseError
  | IncompatibleProtocolError;

export interface ProtocolClientOptions {
  /**
   * Receives the framing reader's discard notice and, by default, every uncorrelated fault.
   * Defaults to `process.stderr`.
   */
  readonly log?: FrameLog;
  /**
   * Receives every fault that belongs to no pending request: a bad line from the server, an error
   * frame carrying `id: null`, a malformed frame, or a response for an id nobody is waiting on.
   *
   * None of these ends the session, which is the contract (§6 point 3) rather than a leniency:
   * a client that treated an uncorrelated diagnostic as fatal would drop a working connection over
   * a frame that was already an apology.
   */
  readonly onUncorrelated?: (fault: UncorrelatedFault) => void;
  /**
   * What this client calls itself in the handshake. Diagnostics only, on both sides.
   */
  readonly identity?: HandshakeParams;
  /**
   * How long a sent request may go unanswered before it rejects with {@link RequestTimeoutError}.
   *
   * Defaults to {@link DEFAULT_REQUEST_TIMEOUT_MS}. `0` -- or any non-positive or non-finite value
   * -- disables the deadline, and then a request settles only when its response arrives or the
   * transport ends. That is correct for a session driven to EOF and wrong for a long-lived service
   * process, where a response the reader had to refuse -- or one whose `id` was unusable -- leaves
   * the caller waiting on a promise nothing will ever settle. Disabling it is therefore something a
   * caller says out loud rather than something it inherits by saying nothing.
   *
   * Raise it for a workspace big enough that a read-only view legitimately takes longer; the
   * default is chosen to be far above any of the five v1 methods on a real workspace and far below
   * a human's patience with a wedged process. Timing out does **not** free the id: `id-duplicate`
   * is session-wide (§6), so a retry is a new request with a new id.
   *
   * It applies to `session.initialize` as well, where expiring is terminal rather than retryable --
   * see {@link HandshakeTimeoutError}. A caller that would rather wait indefinitely for a handshake
   * than lose the connection to a slow start-up should say so with a larger value, not with `0`.
   */
  readonly requestTimeoutMs?: number;
}

/**
 * Whether one request's frame was handed to {@link FrameTransport.send}.
 *
 * An out-parameter rather than a return value because the thing being reported happens *inside* a
 * call whose only result is a promise that has not settled yet -- and the question is asked
 * precisely when that promise rejects. Only `initialize()` asks it: for every other method the
 * answer changes nothing, since a retry is a new id either way.
 */
interface WriteAttempt {
  written: boolean;
}

interface Pending {
  readonly method: string;
  readonly resolve: (result: JsonObject) => void;
  readonly reject: (error: Error) => void;
  /** Cleared the moment the request settles, however it settles. */
  readonly timer: ReturnType<typeof setTimeout> | null;
}

/**
 * The frame's `id` if it is one a response can be correlated by, else `null`.
 *
 * The same rule as the server's `session.usable_id`, and deliberately the same words: "usable" is
 * narrower than "present", because an id that is absent, `null`, not a string, empty, or holding no
 * UTF-8 encoding correlates nothing, and matching on it would invite this client to hand a response
 * to a request that never asked for it.
 *
 * The last of those is the least obvious and reaches here the same way it reaches the server: an
 * unpaired surrogate is a legal JSON escape that both readers decode, and a frame echoing it back
 * cannot be encoded at all (§4.1's "usable id"). The reference server refuses such a request before
 * it can ever answer under one, so no divergence is reachable against it -- but "one rule, two
 * implementations" is a claim about the rule, not about who happens to be on the other end.
 *
 * **The empty string is the one clause the response envelope does not repeat.** A request `id` is
 * `minLength: 1`; a response `id` is `["string","null"]` and no more, so `{"id":""}` is schema-valid
 * on the way back. It is still uncorrelatable -- this client's own ids are non-empty, and an id it
 * never sent matches nothing -- so it is judged exactly as `null` is: the frame goes to the
 * uncorrelated sink and the requests in flight keep waiting. §2 records the asymmetry and why v1
 * documents it instead of tightening a frozen schema to refuse a frame no conformant server emits.
 */
export function usableId(payload: JsonObject): string | null {
  const value = payload["id"];
  if (typeof value !== "string" || value.length === 0) {
    return null;
  }
  return loneSurrogateIndex(value) >= 0 ? null : value;
}

/**
 * One client connection: which ids are outstanding, and what the server said it can do.
 *
 * Requests are correlated strictly by `id`, never by arrival order. v1's server is sequential and
 * answers in order, and this client does not rely on that for a single assertion -- which is what
 * makes a future concurrent server an implementation change rather than a contract change (§6).
 */
export class ProtocolClient {
  private readonly transport: FrameTransport;
  private readonly reader: FrameReader;
  private readonly onUncorrelated: (fault: UncorrelatedFault) => void;
  private readonly identity: HandshakeParams;
  private readonly requestTimeoutMs: number;
  private readonly pending = new Map<string, Pending>();

  private handshake: HandshakeResult | null = null;
  private handshakeInFlight = false;
  /**
   * Whether a handshake on this connection has already been refused with an `error` frame.
   *
   * The retry §4.2 keeps open is worth exactly one attempt, and this is the whole of the bookkeeping
   * that says so. It is a count, not a code: see {@link handshakeFault}.
   */
  private handshakeRefused = false;
  private failure: ProtocolClientError | null = null;
  private closed = false;
  private issued = 0;

  constructor(transport: FrameTransport, options: ProtocolClientOptions = {}) {
    this.transport = transport;
    const log = options.log ?? ((message: string): void => void process.stderr.write(message));
    this.reader = new FrameReader({ log });
    this.onUncorrelated =
      options.onUncorrelated ?? ((fault: UncorrelatedFault): void => log(`${fault.message}\n`));
    this.identity = options.identity ?? { client: "headless", client_version: "0.1.0" };
    const deadline = options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    this.requestTimeoutMs = Number.isFinite(deadline) && deadline > 0 ? deadline : 0;
  }

  /** Whether `session.initialize` has completed successfully. */
  get initialized(): boolean {
    return this.handshake !== null;
  }

  /**
   * The capability list the server advertised, empty before the handshake.
   *
   * The array itself is frozen, not merely typed `readonly`: it is this client's own state, and the
   * guard rule 5 asks for is worth nothing if a caller can widen the list it is checked against.
   */
  get capabilities(): readonly string[] {
    return this.handshake === null ? NO_CAPABILITIES : this.handshake.methods;
  }

  /**
   * The server's own version -- informational, and read by nothing in this client.
   *
   * `null` before the handshake. Exposed for bug reports and for a status line; using it to decide
   * whether a method exists is the mistake extensibility rule 5 exists to name.
   */
  get serverVersion(): string | null {
    return this.handshake === null ? null : this.handshake.server_version;
  }

  /** The contract version the server implements, `null` before the handshake. */
  get protocolVersion(): string | null {
    return this.handshake === null ? null : this.handshake.protocol_version;
  }

  /**
   * Whether the server advertised `method`.
   *
   * Membership in the advertised list, and nothing else: no local vocabulary is consulted, so a
   * capability this client has never heard of is supported and one it knows by name is not.
   */
  supports(method: string): boolean {
    return this.capabilities.includes(method);
  }

  /**
   * Negotiate the session. Resolves with the capability list; rejects without it.
   *
   * A handshake that failed *retryably* leaves the client uninitialized rather than
   * half-initialized: the server's own state machine says the same thing, so a client that recorded
   * a capability list it never received would be describing a session neither side is in. Exactly
   * two failures are retryable, and both are ones where the server provably negotiated nothing --
   * a frame this client could not encode, which never reached the transport, and the *first*
   * handshake the server *refused* with an `error` frame, whose corrected retry §4.2 keeps
   * serviceable. The second refusal on one connection is not: the correction was made and answered
   * the same way, so retrying again is the same move, and this client stops rather than loops.
   *
   * Every other way this can fail once the frame is written -- the deadline, a result that is not
   * the shape §2 requires, a response that is neither a result nor a readable refusal, a transport
   * that threw -- fails the *session* with {@link HandshakeFailedError}, because none of them can
   * tell this client whether the server read the frame, and a client that guessed "no" would be
   * inviting the one refusal that is terminal.
   */
  async initialize(params: HandshakeParams = this.identity): Promise<HandshakeResult> {
    if (this.handshake !== null) {
      throw new HandshakeStateError(
        "this session is already initialized; a session is negotiated once, and a second " +
          "handshake is `handshake-duplicate` on the wire",
      );
    }
    if (this.handshakeInFlight) {
      throw new HandshakeStateError("a handshake is already in flight on this session");
    }

    // The one thing the catch below cannot reconstruct from the fault it is handed: whether these
    // bytes ever became the peer's problem. `request` flips it immediately before the write.
    const attempt: WriteAttempt = { written: false };
    this.handshakeInFlight = true;
    try {
      const result = await this.request(
        SESSION_INITIALIZE,
        { client: params.client, client_version: params.client_version },
        attempt,
      );
      const handshake = this.readHandshake(result);
      this.handshake = handshake;
      return handshake;
    } catch (cause: unknown) {
      throw this.handshakeFault(cause, attempt.written);
    } finally {
      this.handshakeInFlight = false;
    }
  }

  /**
   * What a failed `initialize()` raises: the fault itself when the session survives it, or this
   * session's failure when it does not.
   *
   * The judgment is made here, in one place, rather than at each throw site, because "which faults
   * are terminal for a handshake?" is a single question with a single answer and a list maintained
   * at several sites is a list that grows a hole. It is deliberately phrased as two *permissions*
   * rather than an enumeration of the terminal cases: a fault this method does not recognize ends
   * the session, so the next fault added to this file cannot silently inherit the retry that the
   * two named cases have earned.
   *
   * The refusal permission is spent by being used, which is the one structural fact that keeps a
   * non-conformant peer from turning a retry into a loop. A server that refuses a *first* handshake
   * with the code meaning "already initialized" has told this client something §4.2 says cannot
   * happen; the client cannot tell that from a `params-invalid` it should correct without reading
   * codes it is obliged to carry through unjudged, so it does not try to. It allows the correction
   * once and then concludes from the second refusal what it could not conclude from the first.
   *
   * Separate from {@link failSession} because nothing is outstanding by the time this runs -- the
   * handshake's own request left the registry on the way to rejecting -- and reporting the fault to
   * {@link ProtocolClientOptions.onUncorrelated} as well would tell the caller twice about a
   * failure it is already being handed.
   */
  private handshakeFault(cause: unknown, written: boolean): unknown {
    if (!written) {
      // Nothing reached the transport: a payload this client refused to encode, or a session that
      // had already failed or closed before the id was spent. The peer saw no handshake at all.
      return cause;
    }
    if (cause instanceof ProtocolError && !this.handshakeRefused) {
      // The server refused it, and a refusal is a decision: §4.2 decides every one of them at or
      // before the step that flips `initialized`, so the corrected retry is served rather than
      // answered `handshake-duplicate`. Once only -- a peer that refuses the correction too is one
      // whose refusal this client has no basis to keep reading as "nothing was negotiated".
      this.handshakeRefused = true;
      return cause;
    }
    if (cause instanceof TransportClosedError) {
      // The stream ended under the handshake. Retrying is refused with this same fault -- `closed`
      // never clears -- so the caller is already being told to reconnect, in the words that
      // describe what actually happened.
      return cause;
    }
    if (this.failure === null) {
      const reason = cause instanceof Error ? cause : new Error(String(cause));
      this.failure = this.terminalHandshakeFailure(reason);
    }
    return this.failure;
  }

  /**
   * Dress a terminal handshake fault as the failure this session carries from here on.
   *
   * Three shapes rather than one, because the three say different things to whoever reads the
   * message: nothing came back, the refusal came back twice, or the answer could not be read.
   */
  private terminalHandshakeFailure(reason: Error): HandshakeFailedError {
    if (reason instanceof RequestTimeoutError) {
      return new HandshakeTimeoutError(reason);
    }
    if (reason instanceof ProtocolError) {
      return new HandshakeFailedError(
        reason,
        `${JSON.stringify(SESSION_INITIALIZE)} was refused twice on this connection -- ` +
          `${reason.message}; the retry §4.2 keeps open has been spent, and a peer that refuses ` +
          "the corrected handshake as well will refuse every further one -- this session is " +
          "unusable and a new connection is the recovery",
      );
    }
    return new HandshakeFailedError(reason);
  }

  /**
   * Call one advertised method and resolve with its `result` verbatim.
   *
   * "Verbatim" is load-bearing: for a service method the result *is* the application service's own
   * `Result` JSON -- `ok`, `data`, `issues` -- and a resolved promise carrying `ok: false` is the
   * normal, expected outcome of an assessment that refused. Only an `error` frame rejects.
   */
  async call(method: string, params: JsonObject): Promise<JsonObject> {
    if (this.failure !== null) {
      throw this.failure;
    }
    if (this.closed) {
      throw new TransportClosedError(
        `${JSON.stringify(method)} was refused locally: the transport is closed`,
      );
    }
    if (this.handshake === null) {
      throw new HandshakeRequiredError(method);
    }
    if (!this.supports(method)) {
      throw new MethodUnavailableError(method, this.capabilities);
    }
    return this.request(method, params);
  }

  /**
   * Feed one chunk of the server's output.
   *
   * Never throws for anything the peer can do. A refused line is reported and reading continues at
   * the next LF, which is what "the server answers, resynchronizes, and keeps serving" looks like
   * from this end.
   */
  receive(chunk: Uint8Array): void {
    for (const outcome of this.reader.push(chunk)) {
      if (outcome.error !== null) {
        this.onUncorrelated(outcome.error);
        continue;
      }
      this.handleFrame(outcome.payload);
    }
  }

  /**
   * End of the server's output. Every outstanding request is rejected, and nothing more is sent.
   *
   * The unterminated-tail rule (framing rule 9) is the reader's: bytes with no LF are an incomplete
   * read, discarded with a note to the log and no error raised for them.
   */
  end(): void {
    this.reader.end();
    if (this.closed) {
      return;
    }
    this.closed = true;
    for (const [id, waiting] of this.drain()) {
      waiting.reject(
        new TransportClosedError(
          `the transport closed with ${JSON.stringify(waiting.method)} (id ${JSON.stringify(id)}) ` +
            "still in flight",
        ),
      );
    }
  }

  /**
   * Send one request and register the id it will be answered under.
   *
   * `attempt`, when given, is flipped the instant the frame becomes the transport's -- and therefore
   * possibly the peer's. See {@link WriteAttempt}.
   */
  private request(method: string, params: JsonObject, attempt?: WriteAttempt): Promise<JsonObject> {
    if (this.failure !== null) {
      return Promise.reject(this.failure);
    }
    if (this.closed) {
      return Promise.reject(
        new TransportClosedError(
          `${JSON.stringify(method)} was refused locally: the transport is closed`,
        ),
      );
    }

    // Ids are drawn from a counter that only ever moves forward, because `id-duplicate` means
    // "reused anywhere in this session" (§6) rather than "in flight twice". They are strings from
    // the start: the request envelope requires a non-empty string, and a number stringified late is
    // a number that gets stringified differently somewhere.
    this.issued += 1;
    const id = String(this.issued);

    let frame: Uint8Array;
    try {
      frame = encodeFrame({ protocol: PROTOCOL_TOKEN, id, method, params });
    } catch (cause: unknown) {
      // A payload this client cannot serialize is this client's defect, caught before a byte
      // reaches the stream -- and before an id is registered for an answer that will never come.
      return Promise.reject(cause instanceof Error ? cause : new Error(String(cause)));
    }

    return new Promise<JsonObject>((resolve, reject) => {
      // The clock starts before the bytes go out rather than after: a `send` that blocks is part of
      // the wait the caller asked to bound. `unref` keeps a pending deadline from holding a process
      // open on its own -- a client waiting on an answer is not a reason to stay alive.
      let timer: ReturnType<typeof setTimeout> | null = null;
      if (this.requestTimeoutMs > 0) {
        timer = setTimeout(() => {
          if (this.take(id) !== undefined) {
            reject(new RequestTimeoutError(method, id, this.requestTimeoutMs));
          }
        }, this.requestTimeoutMs);
        timer.unref();
      }

      this.pending.set(id, { method, resolve, reject, timer });
      // Set before the write, not after it: a `send` that throws may still have put every byte on
      // the wire, and a client that assumed otherwise would retry a handshake the server has read.
      if (attempt !== undefined) {
        attempt.written = true;
      }
      try {
        this.transport.send(frame);
      } catch (cause: unknown) {
        this.take(id);
        reject(cause instanceof Error ? cause : new Error(String(cause)));
      }
    });
  }

  /**
   * Take one request out of the registry and stop its clock, or `undefined` if it is not there.
   *
   * Every settlement path goes through here -- a response, a fault, a deadline, a refused write, end
   * of input -- because a timer left running behind a settled promise is a rejection nobody catches.
   */
  private take(id: string): Pending | undefined {
    const waiting = this.pending.get(id);
    if (waiting === undefined) {
      return undefined;
    }
    this.pending.delete(id);
    if (waiting.timer !== null) {
      clearTimeout(waiting.timer);
    }
    return waiting;
  }

  /**
   * Judge one decoded frame and route it to the request it answers, or to the fault sink.
   *
   * **Every member this reads is checked; a member it does not read is ignored, including one the
   * closed response schema has no room for.** That is a decision and not an omission (§6.1): this
   * client validates to the depth at which enforcement would change an answer, and no further. An
   * unknown top-level property changes nothing it would do, so rejecting the frame would throw away
   * a readable answer -- failing the caller's request -- to report a defect the conformance corpus
   * (§7) already fails the server for. Enforcing it would also mean listing the envelope's
   * properties here, a second copy of a schema this client deliberately does not re-derive at
   * runtime, and the same second registry §6.1 refuses for error codes. The same rule governs
   * {@link readError} and {@link readHandshake}.
   */
  private handleFrame(payload: JsonObject): void {
    const token = payload["protocol"];
    if (token !== PROTOCOL_TOKEN) {
      this.failSession(new IncompatibleProtocolError(token));
      return;
    }

    const id = usableId(payload);
    const hasResult = Object.prototype.hasOwnProperty.call(payload, "result");
    const hasError = Object.prototype.hasOwnProperty.call(payload, "error");

    if (hasResult === hasError) {
      this.route(
        id,
        new ResponseInvalidError(
          hasResult
            ? "it carries both `result` and `error`, where the envelope allows exactly one"
            : "it carries neither `result` nor `error`",
          id,
        ),
      );
      return;
    }

    if (hasError) {
      this.route(id, this.readError(payload["error"], id));
      return;
    }

    const result = payload["result"];
    if (!isPlainObject(result)) {
      this.route(id, new ResponseInvalidError("`result` is not a JSON object", id));
      return;
    }

    const waiting = id === null ? undefined : this.take(id);
    if (id === null || waiting === undefined) {
      this.onUncorrelated(new UnmatchedResponseError(id));
      return;
    }
    waiting.resolve(result);
  }

  /** Turn the `error` member of a response into the fault it describes. */
  private readError(value: JsonValue | undefined, id: string | null): ProtocolError | ResponseInvalidError {
    if (!isPlainObject(value)) {
      return new ResponseInvalidError("`error` is not a JSON object", id);
    }
    const code = value["code"];
    const message = value["message"];
    if (typeof code !== "string" || code.length === 0) {
      return new ResponseInvalidError("`error.code` is not a non-empty string", id);
    }
    if (typeof message !== "string" || message.length === 0) {
      return new ResponseInvalidError("`error.message` is not a non-empty string", id);
    }
    return new ProtocolError(code, message, id);
  }

  /** Read the handshake result, or say exactly how it failed the contract. */
  private readHandshake(result: JsonObject): HandshakeResult {
    const serverVersion = result["server_version"];
    const protocolVersion = result["protocol_version"];
    const methods = result["methods"];

    if (typeof serverVersion !== "string" || serverVersion.length === 0) {
      throw new ResponseInvalidError("`server_version` is not a non-empty string", null);
    }
    if (typeof protocolVersion !== "string" || protocolVersion.length === 0) {
      throw new ResponseInvalidError("`protocol_version` is not a non-empty string", null);
    }
    if (!Array.isArray(methods) || methods.some((name) => typeof name !== "string" || name.length === 0)) {
      throw new ResponseInvalidError("`methods` is not an array of non-empty strings", null);
    }
    // `uniqueItems: true`, straight from `protocol-handshake-result.schema.json`. This is the shape
    // half of the check, not the membership half: a repeated entry is a result no conformant server
    // can have sent, so accepting it would make this client the one place a schema-invalid handshake
    // passes for a valid one -- and every later `supports()` would answer from a capability list the
    // server never advertised.
    if (new Set(methods).size !== methods.length) {
      throw new ResponseInvalidError(
        "`methods` repeats an entry, where the contract requires each capability to appear once",
        null,
      );
    }

    // Element shape is checked; membership is not, and must never be. Extensibility rule 3 makes
    // the capability list open, rule 4 makes ignoring an unrecognized entry this client's
    // obligation -- and a client that rejected a list because it contained an unfamiliar name would
    // break on exactly the additive change the whole model is built to allow.
    //
    // Copied and frozen, both halves load-bearing. `readonly` is a compile-time promise and this
    // record is handed to callers and re-exposed through `capabilities`, so without the freeze one
    // `push` past a cast makes `supports()` answer true for a method the server never advertised
    // and `call()` send a request rule 5 says must be refused locally -- the client's own guard,
    // defeated with a cast. Without the copy the freeze would instead reach *into* the decoded
    // payload, freezing an array that belongs to the frame rather than to this client.
    return Object.freeze({
      server_version: serverVersion,
      protocol_version: protocolVersion,
      methods: Object.freeze([...methods] as string[]),
    });
  }

  /** Give a fault to the request it answers, or to the sink when it answers none. */
  private route(id: string | null, fault: ProtocolError | ResponseInvalidError): void {
    const waiting = id === null ? undefined : this.take(id);
    if (id === null || waiting === undefined) {
      this.onUncorrelated(fault);
      return;
    }
    waiting.reject(fault);
  }

  /**
   * End the session on a fault no single request owns.
   *
   * Only the version gate reaches here today, and that is the point: everything else the peer can
   * do is answerable, and a client that ended a session over an answerable fault would be a worse
   * client than the contract asks for. A failed handshake also ends a session, but through
   * {@link handshakeFault} rather than here, precisely because that fault *does* have a request to
   * belong to -- the caller awaiting `initialize()` is handed it, and telling the fault sink as
   * well would report it twice.
   */
  private failSession(fault: IncompatibleProtocolError): void {
    if (this.failure !== null) {
      return;
    }
    this.failure = fault;
    const outstanding = this.drain();
    if (outstanding.length === 0) {
      this.onUncorrelated(fault);
      return;
    }
    for (const [, waiting] of outstanding) {
      waiting.reject(fault);
    }
  }

  /** Take every outstanding request out of the registry, so a rejection cannot re-enter it. */
  private drain(): Array<[string, Pending]> {
    const outstanding = [...this.pending.entries()];
    this.pending.clear();
    for (const [, waiting] of outstanding) {
      if (waiting.timer !== null) {
        clearTimeout(waiting.timer);
      }
    }
    return outstanding;
  }
}
