/**
 * M2Db-1 acceptance suite -- the TypeScript half.
 *
 * **Acceptance responsibilities are split by language, never faked across the boundary.**
 * `tools/assessment/tests/test_m2db1_acceptance.py` owns everything that is a property of the
 * schemas, the registry, the server or the repository -- including extensibility rules 1, 2, 3 and
 * 6. This module owns the two that are properties of a *client*:
 *
 * * **rule 4** -- an old client ignores capabilities it does not recognize;
 * * **rule 5** -- a new client checks for a capability before calling it, rather than assuming a
 *   server version implies a method.
 *
 * A Python test cannot prove either without running Node, and asserting them from there would be
 * faking an acceptance claim across a language boundary. It also owns §6.1, the client's side of the
 * version contract, which the freeze wrote down precisely because it had been settled here first.
 *
 * `client.test.ts` covers the same ground unit by unit. This module is deliberately not a copy of
 * it: every case here is phrased as the *meeting* the rule exists to survive -- an old client at a
 * newer server, a new client at an older one -- and asserts the property rather than the mechanism,
 * so a reimplemented client is judged by what it does rather than by how it does it.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  HandshakeRequiredError,
  IncompatibleProtocolError,
  MethodUnavailableError,
  PROTOCOL_TOKEN,
  ProtocolClient,
  ProtocolError,
  SESSION_INITIALIZE,
  UncorrelatedFault,
} from "../../protocol/client";
import { JsonObject, encodeFrame } from "../../protocol/framing";
import { protocolSourceDir, typeScriptSourcesUnder } from "../support/package-tree";
import { Recorder, rejects } from "../support/protocol-harness";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";

const ROOT = "/srv/assessments/ws-0001";

interface Harness {
  client: ProtocolClient;
  sent: Recorder;
  faults: UncorrelatedFault[];
}

function harness(): Harness {
  const sent = new Recorder();
  const faults: UncorrelatedFault[] = [];
  const client = new ProtocolClient(sent, {
    identity: { client: "acceptance", client_version: "0.1.0" },
    onUncorrelated: (fault) => void faults.push(fault),
  });
  return { client, sent, faults };
}

/** Complete a handshake against a server advertising `methods`, and hand back the harness. */
async function meet(methods: readonly string[], serverVersion = "0.1.0"): Promise<Harness> {
  const context = harness();
  const pending = context.client.initialize();
  context.client.receive(
    encodeFrame({
      protocol: PROTOCOL_TOKEN,
      id: "1",
      result: { server_version: serverVersion, protocol_version: "1.0", methods: [...methods] },
    }),
  );
  await pending;
  return context;
}

describe("extensibility rule 4: an old client ignores capabilities it does not recognize", () => {
  it("meets a server advertising all seven M2Dc methods without flinching", async () => {
    // The meeting this rule exists for: today's client, tomorrow's server. It must neither reject
    // the handshake nor lose any capability it does understand.
    const { client, sent } = await meet([...V1_READ_ONLY_METHODS, ...M2DC_MUTATING_METHODS]);

    assert.equal(client.initialized, true);
    for (const method of V1_READ_ONLY_METHODS) {
      assert.equal(client.supports(method), true, method);
    }
    void client.call("scope.show", { root: ROOT });
    assert.equal(sent.frames.length, 2, "a longer capability list must not disturb ordinary calls");
  });

  it("carries an unrecognized capability through rather than filtering it away", async () => {
    // "Ignores" means "does not choke on", not "discards": the client has no list of its own to
    // intersect against, so an unknown name is simply a capability it was not written to use.
    const invented = "some.method.this.client.has.never.heard.of";
    const { client } = await meet([...V1_READ_ONLY_METHODS, invented]);

    assert.equal(client.supports(invented), true);
    assert.deepEqual(client.capabilities, [...V1_READ_ONLY_METHODS, invented]);
  });

  it("treats the advertised list as the whole surface, in either direction", async () => {
    // A shorter list is as ordinary as a longer one. Rule 4 and rule 5 are the same property seen
    // from the two sides of a version gap, which is why neither is allowed a local method list.
    const older = await meet(["workspace.show"]);
    assert.deepEqual(older.client.capabilities, ["workspace.show"]);

    const newer = await meet([...V1_READ_ONLY_METHODS, "plan.freeze"]);
    assert.equal(newer.client.capabilities.length, 6);
  });
});

describe("extensibility rule 5: a new client checks a capability before calling it", () => {
  it("refuses locally, and writes not one byte, when the server never advertised the method", async () => {
    // A new client at an older server. The gap is reported here rather than discovered as a
    // `method-unknown` round trip -- and "attempts no method" is asserted as bytes on the wire.
    const { client, sent } = await meet(["workspace.show", "intake.show"]);
    const error = await rejects(client.call("plan.show", { root: ROOT }), MethodUnavailableError);

    assert.equal(error.method, "plan.show");
    assert.deepEqual(error.capabilities, ["workspace.show", "intake.show"]);
    assert.equal(sent.frames.length, 1, "only the handshake may have reached the wire");
  });

  it("refuses every method before the handshake, since nothing has been advertised yet", async () => {
    const { client, sent } = harness();

    for (const method of V1_READ_ONLY_METHODS) {
      await rejects(client.call(method, { root: ROOT }), HandshakeRequiredError);
    }
    assert.deepEqual(sent.bytes, []);
    assert.deepEqual(client.capabilities, []);
  });

  it("never infers a method from server_version, in either direction", async () => {
    // `server_version` is informational. A high version with a short list must not unlock a method,
    // and an unknown version with a full list must not lock one -- the two failure modes a version
    // check would produce.
    const ahead = await meet(["workspace.show"], "99.9.9");
    assert.equal(ahead.client.serverVersion, "99.9.9");
    assert.equal(ahead.client.supports("plan.show"), false);
    await rejects(ahead.client.call("plan.show", { root: ROOT }), MethodUnavailableError);
    assert.equal(ahead.sent.frames.length, 1);

    const behind = await meet(V1_READ_ONLY_METHODS, "0+unknown");
    assert.equal(behind.client.serverVersion, "0+unknown");
    for (const method of V1_READ_ONLY_METHODS) {
      assert.equal(behind.client.supports(method), true, method);
      void behind.client.call(method, { root: ROOT });
    }
    assert.equal(behind.sent.frames.length, 1 + V1_READ_ONLY_METHODS.length);
  });

  it("checks against a list the caller cannot widen", async () => {
    // Rule 5 is a guard, and a guard whose subject is a live array is a guard that can be defeated
    // by accident: one `push` on the list the client handed out, and `supports()` starts answering
    // for a method the server never advertised while `call()` starts sending it. The rule is only
    // structural if the advertised list is the server's answer and stays it.
    const { client, sent } = await meet(V1_READ_ONLY_METHODS);
    const advertised = client.capabilities;

    for (const method of M2DC_MUTATING_METHODS) {
      assert.throws(() => (advertised as string[]).push(method), TypeError, method);
      assert.equal(client.supports(method), false, method);
      await rejects(client.call(method, { root: ROOT }), MethodUnavailableError);
    }
    assert.deepEqual(client.capabilities, V1_READ_ONLY_METHODS);
    assert.equal(sent.frames.length, 1, "not one unadvertised method may reach the wire");
  });

  it("refuses a mutating method that no v1.0 server advertises", async () => {
    // The client-side mirror of "no mutating method is reachable over the protocol". Against a real
    // v1.0 server the check fires locally, so M2Dc's methods cannot be half-reached by a client
    // written ahead of them.
    const { client, sent } = await meet(V1_READ_ONLY_METHODS);

    for (const method of M2DC_MUTATING_METHODS) {
      const error = await rejects(client.call(method, { root: ROOT }), MethodUnavailableError);
      assert.equal(error.method, method);
    }
    assert.equal(sent.frames.length, 1, "not one mutating call may reach the wire");
  });
});

describe("what makes rules 4 and 5 structural rather than remembered", () => {
  it("names no method but session.initialize anywhere under src/protocol", () => {
    // The server's capability list is the *only* authority on what may be called. A local list of
    // the five would be a second method registry, and both rules would hold only until the sixth
    // method arrived. Scoped to the whole protocol layer, so the list cannot be moved one file
    // sideways.
    const offenders: Record<string, string[]> = {};
    for (const file of typeScriptSourcesUnder(protocolSourceDir())) {
      const source = fs.readFileSync(file, "utf8");
      const named = [...V1_READ_ONLY_METHODS, ...M2DC_MUTATING_METHODS, "plan.review"].filter(
        (method) => source.includes(method),
      );
      if (named.length > 0) {
        offenders[path.basename(file)] = named;
      }
    }
    assert.deepEqual(offenders, {});
  });

  it("does name the one method it must, so the scan above is not vacuous", () => {
    const source = fs.readFileSync(path.join(protocolSourceDir(), "client.ts"), "utf8");
    assert.ok(source.includes(SESSION_INITIALIZE));
  });
});

describe("§6.1: what this client does with a frame it cannot speak", () => {
  it("fails the session on another major version and attempts no method afterwards", async () => {
    const { client, sent } = harness();
    const pending = client.initialize();
    client.receive(
      encodeFrame({
        protocol: "xavet/2",
        id: "1",
        result: { server_version: "1.0.0", protocol_version: "2.0", methods: [...V1_READ_ONLY_METHODS] },
      }),
    );

    const error = await rejects(pending, IncompatibleProtocolError);
    assert.equal(error.expected, PROTOCOL_TOKEN);
    assert.equal(error.received, "xavet/2");
    await rejects(client.call("scope.show", { root: ROOT }), IncompatibleProtocolError);
    assert.equal(sent.frames.length, 1, "no method may be attempted against an incompatible peer");
  });

  it("does not gate on the handshake's protocol_version", async () => {
    // Its minor component moves when methods are added additively (§5), so gating on it would turn
    // every compatible extension into a breaking change -- exactly backwards.
    const context = harness();
    const pending = context.client.initialize();
    context.client.receive(
      encodeFrame({
        protocol: PROTOCOL_TOKEN,
        id: "1",
        result: { server_version: "0.9.0", protocol_version: "1.9", methods: [...V1_READ_ONLY_METHODS] },
      }),
    );
    await pending;

    assert.equal(context.client.protocolVersion, "1.9");
    assert.equal(context.client.supports("scope.show"), true);
  });

  it("carries an unrecognized error code through to the caller", async () => {
    const { client } = await meet(V1_READ_ONLY_METHODS);
    const pending = client.call("scope.show", { root: ROOT });
    client.receive(
      encodeFrame({
        protocol: PROTOCOL_TOKEN,
        id: "2",
        error: { code: "not-a-v1-code", message: "from a peer that should not exist" },
      }),
    );

    assert.equal((await rejects(pending, ProtocolError)).code, "not-a-v1-code");
  });

  it("surfaces an id-null error frame out of band and keeps serving", async () => {
    const { client, faults } = await meet(V1_READ_ONLY_METHODS);
    const pending = client.call("scope.show", { root: ROOT });

    client.receive(
      encodeFrame({
        protocol: PROTOCOL_TOKEN,
        id: null,
        error: { code: "frame-invalid", message: "frame is not a JSON object" },
      }),
    );
    assert.equal(faults.length, 1);
    assert.equal((faults[0] as ProtocolError).id, null);

    client.receive(
      encodeFrame({ protocol: PROTOCOL_TOKEN, id: "2", result: { ok: true, data: null, issues: [] } }),
    );
    assert.equal((await pending)["ok"], true);
    assert.equal(client.initialized, true);
  });

  it("never leaves a client whose only remaining move is one the server must refuse", async () => {
    // The client-side deadline is client policy (§6.1), but its interaction with the handshake is
    // contract-visible: the server's state machine advances on the frame it *read*, so a client
    // that gave up waiting for the handshake answer cannot retry it -- a second
    // `session.initialize` is `handshake-duplicate`, which is terminal. The obligation this case
    // states is the general one, and it is asserted over every way the handshake can fail after its
    // frame is written rather than over the deadline alone: whichever of them happened, the client
    // must not arrive at a state whose every remaining move is refused.
    //
    // Each entry drives the same client to the same place by a different route -- nothing came
    // back; something came back that is not a result; something came back that is not a readable
    // refusal either. The property is asserted, not the mechanism: no fault class is named, because
    // a reimplemented client is free to raise its own.
    const answers: Array<[string, JsonObject | null]> = [
      ["nothing at all, until the deadline expired", null],
      ["a result that is not the shape §2 requires", {
        result: { server_version: "0.1.0", protocol_version: "1.0", methods: [7] },
      }],
      ["a capability list that repeats an entry", {
        result: { server_version: "0.1.0", protocol_version: "1.0", methods: ["scope.show", "scope.show"] },
      }],
      ["a frame carrying both a result and an error", {
        result: { server_version: "0.1.0", protocol_version: "1.0", methods: [] },
        error: { code: "internal-error", message: "both" },
      }],
      ["a frame carrying neither", {}],
    ];

    for (const [what, answer] of answers) {
      const sent = new Recorder();
      const client = new ProtocolClient(sent, {
        identity: { client: "acceptance", client_version: "0.1.0" },
        requestTimeoutMs: 10,
        onUncorrelated: () => undefined,
      });

      const pending = client.initialize();
      if (answer !== null) {
        client.receive(encodeFrame({ protocol: PROTOCOL_TOKEN, id: "1", ...answer }));
      }
      await rejects(pending, Error);

      // Both moves are refused locally, before a byte, rather than being sent to be refused.
      await rejects(client.initialize(), Error);
      await rejects(client.call("scope.show", { root: ROOT }), Error);
      assert.equal(client.initialized, false, what);
      assert.equal(sent.frames.length, 1, `a second handshake reached the server after ${what}`);
    }
  });

  it("does not loop when a peer refuses a handshake §4.2 says it cannot refuse", async () => {
    // The same obligation by the one route the case above cannot reach: the peer *answers*, and
    // answers with a refusal -- which §4.2 makes retryable, so the client retries, and this peer
    // refuses that too. A conformant server cannot do this: `handshake-duplicate` for a *first*
    // handshake is a refusal at a step it has not reached. But a client cannot tell that from the
    // `params-invalid` it is supposed to correct without reading a code §6.1 obliges it to carry
    // through unjudged, so the retry is bounded by *count* instead: one. After the second refusal
    // every remaining move is refused locally, before a byte, rather than sent to be refused
    // forever. Mechanism-free like its neighbours -- no fault class is named, and the codes here are
    // the *peer's*, not this client's, which is the whole distinction being asserted.
    const { client, sent } = harness();
    const refusal = { code: "handshake-duplicate", message: "this session is already initialized" };

    const first = client.initialize();
    client.receive(encodeFrame({ protocol: PROTOCOL_TOKEN, id: "1", error: refusal }));
    await rejects(first, Error);

    const retry = client.initialize();
    client.receive(encodeFrame({ protocol: PROTOCOL_TOKEN, id: "2", error: refusal }));
    await rejects(retry, Error);

    await rejects(client.initialize(), Error);
    await rejects(client.call("scope.show", { root: ROOT }), Error);
    assert.equal(client.initialized, false);
    assert.equal(sent.frames.length, 2, "a third session.initialize never reaches the server");
  });

  it("still serves the retry when the handshake was refused, or never written", async () => {
    // The complement, and the reason the rule above is stated as "not refused" rather than "not
    // answered": §4.2 decides every refusal at or before the step that would flip the server's
    // `initialized` flag, and a frame the encoder would not produce was never read by anyone. A
    // client that failed the session on these would turn the ordinary `params-invalid` recovery
    // into a lost connection -- the opposite mistake, and just as expensive.
    const refused = harness();
    const first = refused.client.initialize();
    refused.client.receive(
      encodeFrame({
        protocol: PROTOCOL_TOKEN,
        id: "1",
        error: { code: "params-invalid", message: "$.client: 'client' is a required property" },
      }),
    );
    await rejects(first, ProtocolError);

    const retry = refused.client.initialize();
    refused.client.receive(
      encodeFrame({
        protocol: PROTOCOL_TOKEN,
        id: "2",
        result: { server_version: "0.1.0", protocol_version: "1.0", methods: [...V1_READ_ONLY_METHODS] },
      }),
    );
    await retry;
    assert.equal(refused.client.initialized, true);
    assert.equal(refused.sent.frames.length, 2, "the retry is a real second handshake, not a local no-op");

    const unwritable = harness();
    // An unpaired surrogate has no UTF-8 encoding, so this frame cannot exist (framing rule 8).
    await rejects(unwritable.client.initialize({ client: "acceptance", client_version: "\udcff" }), Error);
    assert.deepEqual(unwritable.sent.bytes, [], "nothing was written, so nothing can have been read");

    const second = unwritable.client.initialize();
    unwritable.client.receive(
      encodeFrame({
        protocol: PROTOCOL_TOKEN,
        id: "2",
        result: { server_version: "0.1.0", protocol_version: "1.0", methods: [...V1_READ_ONLY_METHODS] },
      }),
    );
    await second;
    assert.equal(unwritable.client.initialized, true);
  });
});
