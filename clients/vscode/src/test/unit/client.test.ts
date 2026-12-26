/**
 * The `xavet/1` client: correlation, handshake, version check and capability check (M2Db-1).
 *
 * Two things this suite refuses to do, because doing either would make it agree with itself rather
 * than with the contract:
 *
 * * It never hand-writes the bytes the client is supposed to emit. Outgoing frames are read back
 *   with the client's own decoder -- already proven byte-exact against the shared corpus in
 *   `framing.test.ts` -- and the handshake and `scope.show` frames are additionally compared **byte
 *   for byte** against the committed `fixtures/framing/accept/` requests. The corpus was authored
 *   for exactly this session (`handshake-request.bin` is id `1`, `service-request.bin` is id `2`),
 *   so a client whose id policy, key order or compaction drifted fails here rather than in M2Db-2.
 * * It never asserts that responses arrive in order. v1's server is sequential and this client does
 *   not depend on that anywhere, which is what keeps a future concurrent server an implementation
 *   change rather than a contract change (§6). Several cases answer *out* of order on purpose.
 *
 * Extensibility rules 4 and 5 live here and nowhere else: they are properties of a client, and a
 * Python test could only fake them across a language boundary.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  DEFAULT_REQUEST_TIMEOUT_MS,
  HandshakeFailedError,
  HandshakeRequiredError,
  HandshakeStateError,
  HandshakeTimeoutError,
  IncompatibleProtocolError,
  MethodUnavailableError,
  PROTOCOL_TOKEN,
  ProtocolClient,
  ProtocolError,
  RequestTimeoutError,
  ResponseInvalidError,
  SESSION_INITIALIZE,
  TransportClosedError,
  UncorrelatedFault,
  UnmatchedResponseError,
  usableId,
} from "../../protocol/client";
import { FrameError, JsonObject, MAX_FRAME_BYTES, encodeFrame } from "../../protocol/framing";
import {
  framingFixture,
  protocolSchemasDir,
  protocolSourceDir,
  typeScriptSourcesUnder,
} from "../support/package-tree";
import { Recorder, rejects } from "../support/protocol-harness";

/** The identity the committed `handshake-request.bin` fixture was written with. */
const IDENTITY = { client: "headless", client_version: "0.1.0" } as const;

/** The five read-only methods of v1.0, as `handshake-response.bin` advertises them. */
const V1_READ_ONLY_METHODS: readonly string[] = [
  "workspace.show",
  "workspace.validate",
  "intake.show",
  "scope.show",
  "plan.show",
];

/** The workspace root the committed `service-request.bin` fixture names. */
const FIXTURE_ROOT = "/srv/assessments/ws-0001";

/** A client wired to a recorder, with every uncorrelated fault collected rather than logged. */
function harness(): {
  client: ProtocolClient;
  sent: Recorder;
  faults: UncorrelatedFault[];
  logged: string[];
} {
  const sent = new Recorder();
  const faults: UncorrelatedFault[] = [];
  const logged: string[] = [];
  const client = new ProtocolClient(sent, {
    identity: IDENTITY,
    log: (message) => void logged.push(message),
    onUncorrelated: (fault) => void faults.push(fault),
  });
  return { client, sent, faults, logged };
}

/** Feed the client one server frame. */
function reply(client: ProtocolClient, frame: JsonObject): void {
  client.receive(encodeFrame(frame));
}

/** A handshake result advertising `methods`, with a version that must never matter. */
function handshakeResult(methods: readonly string[], serverVersion = "0.1.0"): JsonObject {
  return {
    server_version: serverVersion,
    protocol_version: "1.0",
    methods: [...methods],
  };
}

/** Complete a handshake and return the harness, so the interesting cases start after it. */
async function initialized(
  methods: readonly string[] = V1_READ_ONLY_METHODS,
  serverVersion = "0.1.0",
): Promise<ReturnType<typeof harness>> {
  const context = harness();
  const pending = context.client.initialize();
  reply(context.client, {
    protocol: PROTOCOL_TOKEN,
    id: "1",
    result: handshakeResult(methods, serverVersion),
  });
  await pending;
  return context;
}

describe("the client's outgoing frames", () => {
  it("emits the committed handshake request byte for byte", async () => {
    // The strongest available statement that this client and the Python server were written
    // against one contract: the bytes are the corpus's, not this test's.
    const { client, sent } = harness();
    const pending = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await pending;

    assert.deepEqual(sent.only(), {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      method: SESSION_INITIALIZE,
      params: { client: "headless", client_version: "0.1.0" },
    });
    assert.deepEqual(sent.bytes[0], framingFixture("accept", "handshake-request.bin"));
  });

  it("emits the committed service request byte for byte as the session's second frame", async () => {
    const { client, sent } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    assert.deepEqual(sent.bytes[1], framingFixture("accept", "service-request.bin"));

    client.receive(framingFixture("accept", "service-response-ok.bin"));
    assert.deepEqual(await pending, {
      ok: true,
      data: { profile_id: "sut-0001", scope: { in_scope: ["G1", "G2"] } },
      issues: [],
    });
  });

  it("spends a fresh, non-empty, usable id on every request", async () => {
    const { client, sent } = await initialized();
    void client.call("scope.show", { root: FIXTURE_ROOT });
    void client.call("intake.show", { root: FIXTURE_ROOT });

    const ids = sent.frames.map((frame) => usableId(frame));
    // `id-duplicate` means "reused anywhere in this session" (§6), so a counter that only moves
    // forward is the contract's own requirement rather than a convenience.
    assert.deepEqual(ids, ["1", "2", "3"]);
    assert.equal(new Set(ids).size, ids.length);
  });

  it("calls an id unusable on exactly the four grounds `session.usable_id` does", () => {
    // "The same rule as the server's `session.usable_id`, and deliberately the same words" is a
    // claim this suite is the only thing holding. The fourth ground -- a string with no UTF-8
    // encoding -- is the one a reference server never produces, which is precisely why nothing else
    // would catch the two sides drifting apart on it.
    assert.equal(usableId({ id: "2" }), "2");
    assert.equal(usableId({ id: "\u{1f600}" }), "\u{1f600}", "an astral character is encodable");

    assert.equal(usableId({}), null, "absent");
    assert.equal(usableId({ id: null }), null, "null");
    assert.equal(usableId({ id: 2 }), null, "not a string");
    assert.equal(usableId({ id: "" }), null, "empty");
    assert.equal(usableId({ id: "\udcff" }), null, "no UTF-8 encoding");
    assert.equal(usableId({ id: "ok-\ud800-so-far" }), null, "no UTF-8 encoding, mid-string");
  });
});

describe("request/response correlation", () => {
  it("resolves each request from the response carrying its id, whatever the order", async () => {
    const { client } = await initialized();
    const first = client.call("scope.show", { root: FIXTURE_ROOT });
    const second = client.call("intake.show", { root: FIXTURE_ROOT });

    // Answered back to front on purpose. A client that matched by arrival order would hand each
    // caller the other one's answer and stay green against a sequential server.
    reply(client, { protocol: PROTOCOL_TOKEN, id: "3", result: { ok: true, data: { who: "intake" }, issues: [] } });
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: { who: "scope" }, issues: [] } });

    assert.deepEqual((await first).data, { who: "scope" });
    assert.deepEqual((await second).data, { who: "intake" });
  });

  it("leaves a pending request pending when a response names an id nobody asked for", async () => {
    const { client, faults } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });

    reply(client, { protocol: PROTOCOL_TOKEN, id: "99", result: { ok: true, data: null, issues: [] } });
    assert.equal(faults.length, 1);
    assert.ok(faults[0] instanceof UnmatchedResponseError);
    assert.equal((faults[0] as UnmatchedResponseError).id, "99");

    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: { who: "scope" }, issues: [] } });
    assert.deepEqual((await pending).data, { who: "scope" });
  });

  it("treats an empty response id exactly as it treats null", async () => {
    // The asymmetry §2 documents rather than repairs: the request envelope makes `id`
    // `minLength: 1`, the response envelope does not, so `{"id":""}` is schema-valid coming back and
    // uncorrelatable at both ends -- no conformant server emits it (`usable_id` maps "" to `None`,
    // which is `null` on the wire) and no client ever sent a request it could match. Pinned on both
    // frames a response can be, because the routing is two code paths, and pinned rather than fixed
    // because tightening the frozen envelope would move a pinned digest to refuse a frame nothing
    // produces. This is the written v2 constraint.
    const { client, faults } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });

    reply(client, { protocol: PROTOCOL_TOKEN, id: "", result: { ok: true, data: null, issues: [] } });
    reply(client, { protocol: PROTOCOL_TOKEN, id: "", error: { code: "internal-error", message: "x" } });

    assert.equal(faults.length, 2);
    assert.ok(faults[0] instanceof UnmatchedResponseError);
    assert.equal((faults[0] as UnmatchedResponseError).id, null, "an empty id is not a correlator");
    assert.ok(faults[1] instanceof ProtocolError);
    assert.equal((faults[1] as ProtocolError).id, null);

    // And neither frame settled, failed or disturbed the request actually in flight.
    assert.equal(client.initialized, true);
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: { who: "scope" }, issues: [] } });
    assert.deepEqual((await pending).data, { who: "scope" });
  });

  it("ignores a response property the closed envelope has no room for", async () => {
    // Deliberate, and stated in §6.1 rather than left implicit: this client validates to the depth
    // at which enforcement would change an answer. The response, error and handshake-result schemas
    // are closed, so a server emitting an extra property has left `xavet/1` and the conformance
    // corpus is what fails it -- rejecting here would instead fail the *caller's* request over a
    // member the client does not read, and would mean keeping a copy of the envelope's property
    // list in `client.ts`. All three readers are covered, since the tolerance is three code paths.
    const { client, faults } = await initialized();

    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "2",
      result: { ok: true, data: { who: "scope" }, issues: [] },
      trace_id: "abc",
    });
    assert.deepEqual((await pending).data, { who: "scope" });

    const refused = client.call("plan.show", { root: FIXTURE_ROOT });
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "3",
      error: { code: "internal-error", message: "boom", retry_after_ms: 10 },
      trace_id: "def",
    });
    const error = await rejects(refused, ProtocolError);
    assert.equal(error.code, "internal-error");

    assert.equal(faults.length, 0, "an ignored property is not a fault either");
  });

  it("ignores a handshake-result property the closed schema has no room for", async () => {
    const context = harness();
    const pending = context.client.initialize();
    reply(context.client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      result: { ...handshakeResult(V1_READ_ONLY_METHODS), server_build: "2026-08-09" },
    });

    const result = await pending;
    assert.deepEqual([...result.methods], [...V1_READ_ONLY_METHODS]);
    // The unknown member is ignored, not adopted: the frozen record carries exactly the three
    // fields the contract names.
    assert.deepEqual(Object.keys(result).sort(), ["methods", "protocol_version", "server_version"]);
    assert.equal(context.client.initialized, true);
  });

  it("rejects every outstanding request when the transport ends", async () => {
    const { client } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    client.end();

    const error = await rejects(pending, TransportClosedError);
    assert.match(error.message, /scope\.show/);
    await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), TransportClosedError);
  });

  it("does not register an id for a frame the transport refused", async () => {
    const { client, sent, faults } = await initialized();
    sent.failure = new Error("EPIPE");
    await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), Error);

    // The observable, rather than the absence of one: id `2` was spent on the refused write, so a
    // response naming it belongs to nobody. If the registry had kept the entry, this frame would be
    // routed to it and the sink would stay empty -- which is exactly the regression a test that only
    // called `end()` could not see, since rejecting an already-settled promise is a silent no-op.
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: null, issues: [] } });

    assert.equal(faults.length, 1);
    assert.ok(faults[0] instanceof UnmatchedResponseError);
    assert.equal((faults[0] as UnmatchedResponseError).id, "2");
  });

  it("rejects before registering an id when the payload cannot be encoded", async () => {
    // `encodeFrame`'s refusals reach the caller as a rejection with nothing sent: the id is spent
    // (the counter only moves forward, §6) but no answer is ever owed for it, so nothing may be
    // waiting on it either.
    const { client, sent, faults } = await initialized();

    await rejects(client.call("scope.show", { root: Number.NaN }), FrameError);
    assert.equal(sent.bytes.length, 1, "the refused frame never reached the transport");

    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: null, issues: [] } });
    assert.equal(faults.length, 1);
    assert.ok(faults[0] instanceof UnmatchedResponseError);
  });

  it("refuses a frame it would have to encode past the size cap", async () => {
    const { client, sent } = await initialized();

    const error = await rejects(
      client.call("scope.show", { root: "x".repeat(MAX_FRAME_BYTES) }),
      FrameError,
    );
    assert.equal(error.code, "frame-too-large");
    assert.equal(sent.bytes.length, 1, "only the handshake was ever written");
  });

  it("refuses a frame carrying a string with no UTF-8 encoding", async () => {
    // The frame the *server* used to die echoing. `"\udcff"` survives `JSON.stringify` as a legal
    // escape, so an encoder that let it through would put perfectly valid UTF-8 on the wire carrying
    // a string the peer decodes and then cannot encode -- and must refuse rather than answer.
    // Refused locally instead, which is what keeps the two implementations one contract.
    const { client, sent } = await initialized();

    const error = await rejects(
      client.call("scope.show", { root: "/srv/ws/caf\udce9.md" }),
      FrameError,
    );
    assert.equal(error.code, "frame-invalid");
    assert.equal(sent.bytes.length, 1, "only the handshake was ever written");
  });
});

describe("the request deadline", () => {
  it("is on by default, so no caller inherits an unbounded wait", async () => {
    // The finding this default answers: an opt-in guard against a hang is one every caller has to
    // remember, and the caller that forgets inherits the hang. Asserted through a *short* explicit
    // deadline for the firing behaviour below; here, only that the default is finite and applied.
    const { client } = await initialized();
    assert.ok(DEFAULT_REQUEST_TIMEOUT_MS > 0 && Number.isFinite(DEFAULT_REQUEST_TIMEOUT_MS));

    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    client.end();

    // Settled by end of input, well inside the default -- and the default's timer was cleared with
    // it, which is what `take()` being the single settlement path buys.
    await rejects(pending, TransportClosedError);
  });

  it("is disabled by an explicit 0, and only by an explicit 0", async () => {
    const sent = new Recorder();
    const client = new ProtocolClient(sent, { identity: IDENTITY, requestTimeoutMs: 0 });
    const handshake = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await handshake;

    const pending = client.call("scope.show", { root: FIXTURE_ROOT });

    // Nothing answers it and no clock is running: only end of input settles it. That is correct for
    // a session driven to EOF, and it is now something a caller says rather than something it gets
    // by saying nothing.
    await new Promise((resolve) => setTimeout(resolve, 20));
    client.end();

    await rejects(pending, TransportClosedError);
  });

  it("rejects a request nothing answered within the deadline", async () => {
    const sent = new Recorder();
    const client = new ProtocolClient(sent, { identity: IDENTITY, requestTimeoutMs: 10 });
    const pending = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await pending;

    const error = await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), RequestTimeoutError);

    assert.equal(error.id, "2");
    assert.equal(error.method, "scope.show");
    assert.equal(error.timeoutMs, 10);
  });

  it("does not fire for a request that was answered, and leaves the session usable", async () => {
    const sent = new Recorder();
    const faults: UncorrelatedFault[] = [];
    const client = new ProtocolClient(sent, {
      identity: IDENTITY,
      requestTimeoutMs: 50,
      onUncorrelated: (fault) => void faults.push(fault),
    });
    const handshake = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await handshake;

    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: { who: "scope" }, issues: [] } });
    assert.deepEqual((await pending).data, { who: "scope" });

    // Past the deadline of a request that already settled: a timer left running would either throw
    // an unhandled rejection here or report a fault nobody caused.
    await new Promise((resolve) => setTimeout(resolve, 80));
    assert.deepEqual(faults, []);
  });

  it("fails the session when the handshake is the request that timed out", async () => {
    // The handshake is the one request whose deadline cannot be retried on this connection: the
    // server's state machine advances when it *reads* the frame, so a second `session.initialize`
    // is `handshake-duplicate` (§4.1) and a method call is `handshake-required`. A client left
    // merely uninitialized would have exactly two moves and both are refused; this one fails the
    // session instead and says so.
    const sent = new Recorder();
    const faults: UncorrelatedFault[] = [];
    const client = new ProtocolClient(sent, {
      identity: IDENTITY,
      requestTimeoutMs: 10,
      onUncorrelated: (fault) => void faults.push(fault),
    });

    const error = await rejects(client.initialize(), HandshakeTimeoutError);
    assert.equal(error.id, "1");
    assert.equal(error.timeoutMs, 10);
    assert.match(error.message, /handshake-duplicate/);
    // A deadline is one member of the family, not a case of its own: the same rule ends the session
    // for every handshake that failed after its frame was written without being refused.
    assert.ok(error instanceof HandshakeFailedError);
    assert.ok(error.reason instanceof RequestTimeoutError);

    // Neither remaining move is a wire round trip that would be refused: both reject locally with
    // the same fault, naming the recovery (a new connection) rather than inviting a retry.
    assert.equal(await rejects(client.initialize(), HandshakeTimeoutError), error);
    assert.equal(
      await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), HandshakeTimeoutError),
      error,
    );
    assert.equal(sent.frames.length, 1, "not one further byte after a timed-out handshake");

    // ...and the answer that arrives late is an ordinary uncorrelated frame (§6.1), not a session
    // this client quietly adopts after having told its caller the session was lost.
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    assert.equal(faults.length, 1);
    assert.ok(faults[0] instanceof UnmatchedResponseError);
    assert.equal(client.initialized, false);
  });

  it("leaves an ordinary method timeout retryable, since only the handshake is terminal", async () => {
    // The complement, and the reason the handshake is special-cased rather than the deadline being
    // made fatal everywhere: a service method that timed out costs its id (§6.1) and nothing else.
    const sent = new Recorder();
    const client = new ProtocolClient(sent, { identity: IDENTITY, requestTimeoutMs: 10 });
    const handshake = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await handshake;

    await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), RequestTimeoutError);

    const retry = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, { protocol: PROTOCOL_TOKEN, id: "3", result: { ok: true, data: { who: "scope" }, issues: [] } });
    assert.deepEqual((await retry).data, { who: "scope" });
  });
});

describe("the handshake gate", () => {
  it("refuses a method call before session.initialize, and sends nothing", async () => {
    const { client, sent } = harness();
    const error = await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), HandshakeRequiredError);
    assert.equal(error.method, "scope.show");
    assert.deepEqual(sent.bytes, []);
    assert.equal(client.initialized, false);
  });

  it("refuses a second handshake locally", async () => {
    const { client, sent } = await initialized();
    await rejects(client.initialize(), HandshakeStateError);
    assert.equal(sent.frames.length, 1, "a refused handshake must not reach the wire");
  });

  it("refuses a handshake while one is in flight", async () => {
    const { client } = harness();
    const pending = client.initialize();
    await rejects(client.initialize(), HandshakeStateError);
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await pending;
  });

  it("refuses session.initialize through call(), because it is never an advertised capability", async () => {
    // The server does not advertise the method a client must already have used to discover
    // anything, so the capability check catches a second handshake sent the wrong way.
    const { client, sent } = await initialized();
    await rejects(client.call(SESSION_INITIALIZE, IDENTITY), MethodUnavailableError);
    assert.equal(sent.frames.length, 1);
  });

  it("stays uninitialized when the handshake is refused, and serves the retry", async () => {
    const { client, sent } = harness();
    const refused = client.initialize();
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      error: { code: "params-invalid", message: "$.client: 'client' is a required property" },
    });
    const error = await rejects(refused, ProtocolError);
    assert.equal(error.code, "params-invalid");
    assert.equal(client.initialized, false);
    assert.deepEqual(client.capabilities, []);

    const retry = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await retry;
    assert.equal(client.initialized, true);
    assert.equal(sent.frames.length, 2);
  });

  it("refuses a handshake result that is not the shape the contract requires", async () => {
    const { client } = harness();
    const pending = client.initialize();
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      result: { server_version: "0.1.0", protocol_version: "1.0", methods: ["scope.show", 7] },
    });
    const error = await rejects(pending, HandshakeFailedError);
    assert.ok(error.reason instanceof ResponseInvalidError);
    assert.equal(client.initialized, false);
  });

  it("refuses a capability list that repeats an entry, as the committed schema does", async () => {
    // The shape check is the contract's, not this client's opinion of it: `methods` is
    // `uniqueItems: true` in the frozen schema, so a list with a duplicate is a handshake result no
    // conformant server can have sent. Accepting it would make this client the one place a
    // schema-invalid handshake passes for a valid one -- and `supports()` would then answer from a
    // capability list the server never advertised.
    const schema = JSON.parse(
      fs.readFileSync(path.join(protocolSchemasDir(), "protocol-handshake-result.schema.json"), "utf8"),
    ) as { properties: { methods: { uniqueItems?: boolean } } };
    assert.equal(schema.properties.methods.uniqueItems, true, "the rule under test is the schema's");

    const { client } = harness();
    const pending = client.initialize();
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      result: { server_version: "0.1.0", protocol_version: "1.0", methods: ["scope.show", "scope.show"] },
    });
    const error = await rejects(pending, HandshakeFailedError);
    assert.ok(error.reason instanceof ResponseInvalidError);
    assert.match(error.reason.message, /methods/);
    assert.equal(client.initialized, false);
    assert.deepEqual(client.capabilities, []);
  });

  it("still accepts a capability list whose entries merely resemble one another", async () => {
    // Non-vacuity for the check above: "unique" is about equality, and a client that compared
    // anything looser would refuse the additive growth rules 3 and 4 exist to allow.
    const { client } = await initialized(["plan.show", "plan.review.confirm", "plan.build"]);
    assert.equal(client.supports("plan.review.confirm"), true);
  });
});

describe("a handshake that failed after its frame was written", () => {
  // §6.1's obligation in its general form: a client must not end up in a state whose every
  // remaining move is refused. The deadline was the case that named it, and it was never the only
  // way in -- every one of these leaves the server possibly holding the session negotiated while
  // the client holds no capability list, which is precisely the state where `initialize()` is
  // answered `handshake-duplicate` and every method is answered `handshake-required`.

  /** Assert that `client` has no move left that reaches the wire, and that all of them say why. */
  async function assertSessionUnusable(
    client: ProtocolClient,
    sent: Recorder,
    failure: HandshakeFailedError,
  ): Promise<void> {
    assert.equal(client.initialized, false);
    assert.deepEqual(client.capabilities, []);
    assert.equal(await rejects(client.initialize(), HandshakeFailedError), failure);
    assert.equal(await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), HandshakeFailedError), failure);
    assert.equal(sent.frames.length, 1, "a second handshake must never reach a server that has one");
    assert.match(failure.message, /handshake-duplicate/, "the fault names the recovery");
  }

  it("fails the session for a result the contract's own shape check rejects", async () => {
    // The path the deadline fix left open: `readHandshake` threw, `initialize()` rethrew, and the
    // client was merely uninitialized -- so `call()` said `handshake-required` locally while a
    // retry put a second `session.initialize` on the wire for the server to call
    // `handshake-duplicate`. The server *answered* here, so its state machine has advanced: this
    // is the least ambiguous fatal case of the lot.
    const { client, sent } = harness();
    const pending = client.initialize();
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      result: { server_version: "0.1.0", protocol_version: "1.0", methods: ["scope.show", 7] },
    });

    const error = await rejects(pending, HandshakeFailedError);
    assert.ok(error.reason instanceof ResponseInvalidError);
    await assertSessionUnusable(client, sent, error);
  });

  it("fails the session for every answer that is neither a result nor a readable refusal", async () => {
    // Enumerated rather than sampled, because "only a refusal is retryable" is a claim about the
    // whole space of answers: a frame this client cannot classify is one it cannot conclude
    // anything from, and guessing "the server did not read it" is guessing the one way that ends
    // in a refusal it cannot recover from.
    const unreadable: Array<[string, JsonObject]> = [
      ["both result and error", {
        result: { server_version: "0.1.0", protocol_version: "1.0", methods: [] },
        error: { code: "internal-error", message: "both" },
      }],
      ["neither result nor error", {}],
      ["a result that is not an object", { result: 7 }],
      ["an error member that is not an object", { error: 7 }],
      ["an error member with an empty code", { error: { code: "", message: "refused" } }],
    ];

    for (const [what, members] of unreadable) {
      const { client, sent } = harness();
      const pending = client.initialize();
      reply(client, { protocol: PROTOCOL_TOKEN, id: "1", ...members });

      const error = await rejects(pending, HandshakeFailedError);
      assert.ok(error.reason instanceof ResponseInvalidError, what);
      await assertSessionUnusable(client, sent, error);
    }
  });

  it("fails the session when the transport threw on the handshake write", async () => {
    // The ambiguous one, and the reason the flag is set *before* `send` rather than after it: a
    // write that threw may still have put every byte on the wire. A client that assumed otherwise
    // would retry -- and this transport recovers, so the retry would reach a server that may
    // already hold the session.
    const { client, sent } = harness();
    sent.failure = new Error("EPIPE");
    const error = await rejects(client.initialize(), HandshakeFailedError);
    assert.equal(error.reason.message, "EPIPE");

    sent.failure = null;
    assert.equal(await rejects(client.initialize(), HandshakeFailedError), error);
    assert.equal(await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), HandshakeFailedError), error);
    assert.deepEqual(sent.bytes, [], "the refused write left nothing on the wire, and nothing followed it");
  });

  it("keeps a handshake retryable when its frame never reached the transport", async () => {
    // The deliberate other side of the line. `client_version` holds an unpaired surrogate, so the
    // encoder refuses the frame before a byte exists: the server saw no handshake, cannot have
    // advanced, and the corrected retry is an ordinary first handshake.
    const { client, sent } = harness();
    const refused = await rejects(
      client.initialize({ client: "headless", client_version: "0.1.0\udcff" }),
      FrameError,
    );
    assert.equal(refused.code, "frame-invalid");
    assert.deepEqual(sent.bytes, [], "a frame that could not be encoded is a frame nobody read");

    const retry = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await retry;
    assert.equal(client.initialized, true);
    assert.equal(client.supports("scope.show"), true);
  });

  it("keeps a handshake retryable when the server refused it, whatever the code says", async () => {
    // The other retryable case, and the one §4.2 keeps open on purpose: every refusal is decided at
    // or before the step that would flip the server's `initialized` flag, so a corrected retry
    // under a fresh id is served. Asserted with a code this client has never heard of, because it
    // recognizes none of them -- "the server refused it" is a property of the *frame*, not of a
    // vocabulary this module is not allowed to keep.
    const { client, sent } = harness();
    const refused = client.initialize();
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      error: { code: "not-a-v1-code", message: "from a peer that should not exist" },
    });
    const error = await rejects(refused, ProtocolError);
    assert.equal(error.code, "not-a-v1-code");

    const retry = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: handshakeResult(V1_READ_ONLY_METHODS) });
    await retry;
    assert.equal(client.initialized, true);
    assert.equal(sent.frames.length, 2);
  });

  it("fails the session when the retry is refused too, so a refusal cannot loop", async () => {
    // The retry §4.2 keeps open is worth one attempt, and this is why it is bounded rather than
    // unconditional. A peer that refuses a *first* handshake with `handshake-duplicate` says
    // something §4.2 says cannot happen, and a client that took every refusal as retryable would
    // answer it forever: retry, refused, retry, refused -- `call()` refused locally throughout.
    // That is the state §6.1 forbids, reached by a peer this client cannot detect without reading
    // codes it is obliged to carry through unjudged. Counting the refusals settles it structurally,
    // which is why the case is parametrized over a v1 code and one from no vocabulary at all: the
    // second refusal is terminal because it is the second, not because of what it said.
    for (const code of ["handshake-duplicate", "not-a-v1-code"]) {
      const { client, sent } = harness();
      const first = client.initialize();
      reply(client, { protocol: PROTOCOL_TOKEN, id: "1", error: { code, message: "already" } });
      assert.equal((await rejects(first, ProtocolError)).code, code, "the first refusal is retryable");

      const retry = client.initialize();
      reply(client, { protocol: PROTOCOL_TOKEN, id: "2", error: { code, message: "already" } });
      const failure = await rejects(retry, HandshakeFailedError);
      assert.ok(failure.reason instanceof ProtocolError, code);
      assert.equal(
        failure.reason.code,
        code,
        "the server's own code is carried through in the reason, never swallowed or rewritten",
      );

      // Every remaining move now rejects with that one fault, locally, naming the recovery -- and
      // the third `session.initialize` this loop would otherwise have written does not exist.
      assert.equal(client.initialized, false);
      assert.deepEqual(client.capabilities, []);
      assert.equal(await rejects(client.initialize(), HandshakeFailedError), failure);
      assert.equal(
        await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), HandshakeFailedError),
        failure,
      );
      assert.equal(sent.frames.length, 2, "a third session.initialize never reaches the wire");
      assert.match(failure.message, /new connection is the recovery/);
    }
  });

  it("says the transport closed, rather than that the handshake was lost, when it was", async () => {
    // End of input under a pending handshake is terminal without being ambiguous: `closed` never
    // clears, so the retry is refused locally too -- with the fault that names what actually
    // happened, which is a better diagnostic than a session-failure notice would be.
    const { client, sent } = harness();
    const pending = client.initialize();
    client.end();

    await rejects(pending, TransportClosedError);
    await rejects(client.initialize(), TransportClosedError);
    await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), TransportClosedError);
    assert.equal(sent.frames.length, 1, "nothing follows the handshake onto a closed transport");
  });
});

describe("the protocol version gate", () => {
  it("fails the session on a frame whose protocol is another major, and attempts no method", async () => {
    const { client, sent } = harness();
    const pending = client.initialize();
    reply(client, { protocol: "xavet/2", id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) });

    const error = await rejects(pending, IncompatibleProtocolError);
    assert.equal(error.expected, PROTOCOL_TOKEN);
    assert.equal(error.received, "xavet/2");
    assert.equal(client.initialized, false);

    await rejects(client.call("scope.show", { root: FIXTURE_ROOT }), IncompatibleProtocolError);
    assert.equal(sent.frames.length, 1, "no method may be attempted against an incompatible peer");
  });

  it("fails the session on a frame with no protocol at all", async () => {
    const { client } = harness();
    const pending = client.initialize();
    client.receive(encodeFrame({ id: "1", result: handshakeResult(V1_READ_ONLY_METHODS) }));
    const error = await rejects(pending, IncompatibleProtocolError);
    assert.equal(error.received, undefined);
  });

  it("reports an incompatible peer to the fault sink when nothing is outstanding", () => {
    const { client, faults } = harness();
    reply(client, { protocol: "xavet/2", id: null, error: { code: "frame-invalid", message: "x" } });
    assert.equal(faults.length, 1);
    assert.ok(faults[0] instanceof IncompatibleProtocolError);
  });

  it("does not gate on the handshake's protocol_version", async () => {
    // The frame token is the version gate. `protocol_version`'s minor component moves when methods
    // are added additively, so gating on it would turn every compatible extension into a breaking
    // change -- exactly backwards.
    const { client } = harness();
    const pending = client.initialize();
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "1",
      result: { server_version: "0.1.0", protocol_version: "1.7", methods: [...V1_READ_ONLY_METHODS] },
    });
    await pending;
    assert.equal(client.protocolVersion, "1.7");
    assert.equal(client.supports("scope.show"), true);
  });
});

describe("capability discovery", () => {
  it("never infers a method from server_version", async () => {
    // Both directions, because a version check would be wrong in both. A high version with a short
    // capability list must not unlock a method...
    const ahead = await initialized(["workspace.show"], "99.9.9");
    assert.equal(ahead.client.serverVersion, "99.9.9");
    assert.equal(ahead.client.supports("plan.show"), false);
    const refused = await rejects(
      ahead.client.call("plan.show", { root: FIXTURE_ROOT }),
      MethodUnavailableError,
    );
    assert.equal(refused.method, "plan.show");
    assert.equal(ahead.sent.frames.length, 1, "a locally refused call must send nothing");

    // ...and an unknown version with a full capability list must not lock one.
    const behind = await initialized(V1_READ_ONLY_METHODS, "0+unknown");
    assert.equal(behind.client.serverVersion, "0+unknown");
    for (const method of V1_READ_ONLY_METHODS) {
      assert.equal(behind.client.supports(method), true);
      void behind.client.call(method, { root: FIXTURE_ROOT });
    }
    assert.equal(behind.sent.frames.length, 1 + V1_READ_ONLY_METHODS.length);
  });

  it("ignores capabilities it does not recognize (extensibility rule 4)", async () => {
    // An old client meeting a newer server. It must neither reject the list nor be surprised by it,
    // and every method it does recognize must keep working.
    const { client, sent } = await initialized([
      ...V1_READ_ONLY_METHODS,
      "plan.freeze",
      "some.method.this.client.has.never.heard.of",
    ]);
    assert.equal(client.initialized, true);
    assert.equal(client.supports("some.method.this.client.has.never.heard.of"), true);
    for (const method of V1_READ_ONLY_METHODS) {
      assert.equal(client.supports(method), true);
    }
    void client.call("scope.show", { root: FIXTURE_ROOT });
    assert.equal(sent.frames.length, 2);
  });

  it("checks a capability before calling it and refuses locally when absent (rule 5)", async () => {
    // A new client meeting an older server: the gap is reported here, not discovered as a
    // `method-unknown` round trip.
    const { client, sent } = await initialized(["workspace.show", "intake.show"]);
    const error = await rejects(
      client.call("workspace.validate", { root: FIXTURE_ROOT }),
      MethodUnavailableError,
    );
    assert.equal(error.method, "workspace.validate");
    assert.deepEqual(error.capabilities, ["workspace.show", "intake.show"]);
    assert.equal(sent.frames.length, 1, "a refused call must not reach the wire");
  });

  it("advertises nothing before the handshake", () => {
    const { client } = harness();
    assert.deepEqual(client.capabilities, []);
    assert.equal(client.serverVersion, null);
    assert.equal(client.protocolVersion, null);
    assert.equal(client.supports("scope.show"), false);
  });

  it("hands out a capability list no caller can widen", async () => {
    // Rule 5's guard is only worth what the list it checks against is worth. `readonly` is a
    // compile-time promise, so an array handed out live would make `supports()` answer true for a
    // method the server never advertised -- and `call()` send a request that should have been
    // refused locally -- after one `push` past a cast, which is the accident this shape prevents
    // rather than the sabotage it does not need to.
    const { client, sent } = await initialized(["workspace.show"]);

    assert.ok(Object.isFrozen(client.capabilities), "the advertised list is frozen, not merely typed");
    assert.throws(() => (client.capabilities as string[]).push("plan.freeze"), TypeError);
    assert.equal(client.supports("plan.freeze"), false);
    await rejects(client.call("plan.freeze", { root: FIXTURE_ROOT }), MethodUnavailableError);
    assert.equal(sent.frames.length, 1, "a method the server never advertised must not reach the wire");

    // The list the *refusal* carries is a copy, so a caller inspecting a diagnostic cannot reach
    // back into the session through it either.
    const error = await rejects(client.call("plan.freeze", { root: FIXTURE_ROOT }), MethodUnavailableError);
    assert.notEqual(error.capabilities, client.capabilities);
    assert.ok(Object.isFrozen(error.capabilities));

    // And before the handshake, where the answer is "nothing at all".
    const fresh = harness().client;
    assert.ok(Object.isFrozen(fresh.capabilities));
  });

  it("hands out a handshake result no caller can rewrite", async () => {
    // The same property for the record itself: it is this client's state, returned by value in
    // name only, and `serverVersion`/`protocolVersion`/`supports()` all read through it.
    const { client } = harness();
    const pending = client.initialize();
    reply(client, { protocol: PROTOCOL_TOKEN, id: "1", result: handshakeResult(["workspace.show"]) });
    const handshake = await pending;

    assert.throws(() => {
      (handshake as { server_version: string }).server_version = "99.9.9";
    }, TypeError);
    assert.throws(() => (handshake.methods as string[]).push("plan.freeze"), TypeError);
    assert.equal(client.serverVersion, "0.1.0");
    assert.deepEqual(client.capabilities, ["workspace.show"]);
    assert.equal(client.supports("plan.freeze"), false);
  });

  it("names no method but session.initialize anywhere in its source", () => {
    // The client-side counterpart of "the registry is the only place a method name is matched".
    // A local list of the five would be a second method registry, and extensibility rules 3-5 would
    // be satisfied only until the sixth method arrived.
    const source = fs.readFileSync(path.join(protocolSourceDir(), "client.ts"), "utf8");
    for (const method of [...V1_READ_ONLY_METHODS, "plan.review", "plan.freeze", "workspace.init"]) {
      assert.ok(!source.includes(method), `client.ts names the method ${method}`);
    }
    assert.ok(source.includes(SESSION_INITIALIZE));
  });

  it("keeps the whole protocol layer headless and method-agnostic", () => {
    // The guard above is only as good as its scope: if a second protocol module started naming
    // methods, the client would have a registry again by another name.
    const offenders: string[] = [];
    for (const file of typeScriptSourcesUnder(protocolSourceDir())) {
      const source = fs.readFileSync(file, "utf8");
      if (V1_READ_ONLY_METHODS.some((method) => source.includes(method))) {
        offenders.push(path.basename(file));
      }
    }
    assert.deepEqual(offenders, []);
  });
});

describe("response classes", () => {
  it("drives one session out of the committed response corpus", async () => {
    // The `accept/` fixtures were authored as one transcript -- handshake id `1`, then ids `2`,
    // `3`, `4` -- so the client's id policy and the corpus have to agree for this to correlate at
    // all. What it proves beyond that is section 4's load-bearing distinction: `ok: true` and
    // `ok: false` both *resolve*, because a refused assessment is a legitimate answer; only an
    // `error` frame is a transport fault.
    const { client } = await initialized();
    const ok = client.call("scope.show", { root: FIXTURE_ROOT });
    const refused = client.call("workspace.show", { root: "/srv/assessments/ws-0002" });
    const failed = client.call("plan.show", { root: FIXTURE_ROOT });

    for (const name of [
      "service-response-ok.bin",
      "service-response-failed-result.bin",
      "error-response.bin",
    ]) {
      client.receive(framingFixture("accept", name));
    }

    assert.equal((await ok)["ok"], true);

    const result = await refused;
    assert.equal(result["ok"], false);
    assert.deepEqual(result["issues"], [
      {
        code: "workspace-not-initialized",
        message: "no workspace at /srv/assessments/ws-0002",
        location: "",
      },
    ]);

    const error = await rejects(failed, ProtocolError);
    assert.equal(error.code, "method-unknown");
    assert.equal(error.detail, "no such method: plan.freeze");
    assert.equal(error.id, "4");
  });

  it("surfaces an id-null error frame as uncorrelated, never as a fatal parse failure", async () => {
    const { client, faults } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });

    // The committed fixture, unaltered: the server could not determine an id, and a client that
    // treated that as fatal would drop a working session over a frame that was already an apology.
    client.receive(framingFixture("accept", "error-response-uncorrelated.bin"));

    assert.equal(faults.length, 1);
    const fault = faults[0] as ProtocolError;
    assert.ok(fault instanceof ProtocolError);
    assert.equal(fault.code, "frame-invalid");
    assert.equal(fault.id, null);

    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: null, issues: [] } });
    assert.equal((await pending)["ok"], true);
    assert.equal(client.initialized, true);
  });

  it("rejects a frame carrying both result and error", async () => {
    const { client } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "2",
      result: { ok: true, data: null, issues: [] },
      error: { code: "internal-error", message: "both" },
    });
    const error = await rejects(pending, ResponseInvalidError);
    assert.match(error.message, /exactly one/);
  });

  it("rejects a frame carrying neither result nor error", async () => {
    const { client } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2" });
    await rejects(pending, ResponseInvalidError);
  });

  it("rejects a malformed error member rather than inventing a code for it", async () => {
    const { client } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, { protocol: PROTOCOL_TOKEN, id: "2", error: { code: "", message: "empty" } });
    await rejects(pending, ResponseInvalidError);
  });

  it("carries an unrecognized error code through rather than hiding it", async () => {
    // The code set is closed within a major version, so an unknown code means a defective peer --
    // and being told the code it actually sent is what makes that diagnosable.
    const { client } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    reply(client, {
      protocol: PROTOCOL_TOKEN,
      id: "2",
      error: { code: "not-a-v1-code", message: "from a peer that should not exist" },
    });
    assert.equal((await rejects(pending, ProtocolError)).code, "not-a-v1-code");
  });
});

describe("reading the server's stream", () => {
  it("survives a line that is not a frame and serves the next one", async () => {
    const { client, faults } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });

    client.receive(Buffer.concat([
      Buffer.from("this is not a frame\n", "utf8"),
      encodeFrame({ protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: null, issues: [] } }),
    ]));

    assert.equal(faults.length, 1);
    assert.ok(faults[0] instanceof FrameError);
    assert.equal((faults[0] as FrameError).code, "frame-invalid");
    assert.equal((await pending)["ok"], true);
  });

  it("reassembles a frame split across chunks", async () => {
    const { client } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    const frame = encodeFrame({ protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: { n: 1 }, issues: [] } });
    for (let index = 0; index < frame.length; index += 7) {
      client.receive(frame.subarray(index, Math.min(index + 7, frame.length)));
    }
    assert.deepEqual((await pending).data, { n: 1 });
  });

  it("reports an unterminated tail to the log and answers nothing for it", async () => {
    const { client, faults, logged } = await initialized();
    const pending = client.call("scope.show", { root: FIXTURE_ROOT });
    client.receive(Buffer.from('{"protocol":"xavet/1","id":"2"', "utf8"));
    client.end();

    // Framing rule 9: an unterminated tail is an incomplete read, not a rejected frame. The one
    // outcome whose correct behaviour is silence -- so the request fails on the closed transport,
    // not on a frame that never existed.
    await rejects(pending, TransportClosedError);
    assert.deepEqual(faults, []);
    assert.equal(logged.length, 1);
    assert.match(logged[0] as string, /incomplete read/);
  });
});
