/**
 * The NDJSON framing codec, against the fixtures both languages load (M2Db-1).
 *
 * This is deliberately the same suite as `tools/assessment/tests/test_protocol_framing.py`, case for
 * case, driven by the **same committed bytes** under
 * `tools/assessment/workbench/protocol/fixtures/framing/`. Nothing here generates its own corpus,
 * and nothing here derives an expectation with `JSON.parse`: an assertion that this decoder agrees
 * with `JSON.parse` is a statement about V8, not about the contract. The expectation tables below
 * are written out by hand and are the *same tables* the Python suite holds against the same files --
 * the two agreeing is the entire conformance claim, and the reason M2Db-1 pays for a second
 * implementation at all.
 *
 * The three fixture categories answer three different questions, and conflating any two of them
 * produces a corpus that contradicts its own invariants:
 *
 * * `accept/` -- well-formed bytes that decode to a specific object and that `encodeFrame`
 *   reproduces **byte for byte**. The round trip pins compact separators, UTF-8 without `\u`
 *   escaping, key order and the single trailing LF at once.
 * * `reject/` -- a complete line that is not a frame, asserted to fail for the **specific reason its
 *   filename names**; each fixture carries a canonical frame after the offending line's LF, so
 *   resynchronization is observable within the same input rather than in a hand-built follow-up.
 * * `eof-tail/` -- bytes with no terminating LF. The one category whose correct behaviour is
 *   silence: no frame, no error, and the discard reported to the log (framing rule 9).
 *
 * The 16 MiB cap is the one case with no committed fixture, deliberately: a >16 MiB file would be
 * paid for by every clone forever to test a length comparison. It is generated here out of bytes
 * that are simultaneously invalid UTF-8 *and* invalid JSON, so `frame-too-large` can only be
 * reported by a check that ran before any decoding -- which is what framing rule 10 requires.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  FRAME_INVALID,
  FRAME_TOO_LARGE,
  FrameError,
  FrameOutcome,
  FrameReader,
  JsonObject,
  MAX_FRAME_BYTES,
  REASON_EMPTY_LINE,
  REASON_FRAME_TOO_LARGE,
  REASON_MALFORMED_JSON,
  REASON_NON_FINITE_NUMBER,
  REASON_NOT_AN_OBJECT,
  REASON_NOT_A_JSON_TREE,
  WIRE_CODES_BY_REASON,
  encodeFrame,
  jsonTreeDefect,
  readFrames,
} from "../../protocol/framing";
import {
  FramingCategory,
  framingFixture,
  framingFixtureDir,
  framingFixtureNames,
  protocolSchemasDir,
} from "../support/package-tree";

/**
 * The frame every `reject/` fixture ends with, after the offending line's LF.
 *
 * Resynchronization is not a separate test: a reject fixture that did not carry a following frame
 * could not distinguish "the reader reported the error and carried on" from "the reader gave up".
 */
const RESYNC_FRAME: JsonObject = {
  protocol: "xavet/1",
  id: "resync",
  method: "workspace.show",
  params: { root: "/srv/assessments/ws-0001" },
};

/** What each `accept/` fixture decodes to -- the same table the Python suite holds. */
const ACCEPT_EXPECTATIONS: Readonly<Record<string, JsonObject[]>> = {
  "handshake-request.bin": [
    {
      protocol: "xavet/1",
      id: "1",
      method: "session.initialize",
      params: { client: "headless", client_version: "0.1.0" },
    },
  ],
  "handshake-response.bin": [
    {
      protocol: "xavet/1",
      id: "1",
      result: {
        server_version: "0.1.0",
        protocol_version: "1.0",
        methods: ["workspace.show", "workspace.validate", "intake.show", "scope.show", "plan.show"],
      },
    },
  ],
  "service-request.bin": [
    {
      protocol: "xavet/1",
      id: "2",
      method: "scope.show",
      params: { root: "/srv/assessments/ws-0001" },
    },
  ],
  "service-response-ok.bin": [
    {
      protocol: "xavet/1",
      id: "2",
      result: {
        ok: true,
        data: { profile_id: "sut-0001", scope: { in_scope: ["G1", "G2"] } },
        issues: [],
      },
    },
  ],
  // The load-bearing distinction of section 4: a refused answer travels in a **successful** response
  // frame. Nothing about framing treats it differently, which is the point.
  "service-response-failed-result.bin": [
    {
      protocol: "xavet/1",
      id: "3",
      result: {
        ok: false,
        data: null,
        issues: [
          {
            code: "workspace-not-initialized",
            message: "no workspace at /srv/assessments/ws-0002",
            location: "",
          },
        ],
      },
    },
  ],
  "error-response.bin": [
    {
      protocol: "xavet/1",
      id: "4",
      error: { code: "method-unknown", message: "no such method: plan.freeze" },
    },
  ],
  // `id: null` -- an uncorrelated error frame is a normal frame, not a parse failure.
  "error-response-uncorrelated.bin": [
    {
      protocol: "xavet/1",
      id: null,
      error: { code: "frame-invalid", message: "frame is not a JSON object" },
    },
  ],
  "non-ascii-strings.bin": [
    {
      protocol: "xavet/1",
      id: "5",
      method: "workspace.show",
      params: { root: "/srv/übersicht/ws-€-0003 — 測試" },
    },
  ],
  // An escaped newline inside a string is what makes a line-oriented format safe at all: the frame
  // carries the byte, the framing never sees it.
  "escaped-control-characters.bin": [
    {
      protocol: "xavet/1",
      id: "6",
      error: { code: "internal-error", message: "first line\nsecond line\ttabbed" },
    },
  ],
  "several-frames-in-one-read.bin": [],
};

{
  // Three frames, one read -- the same three the tables above already describe.
  const combined = ACCEPT_EXPECTATIONS["several-frames-in-one-read.bin"];
  for (const name of ["handshake-request.bin", "handshake-response.bin", "service-request.bin"]) {
    const frames = ACCEPT_EXPECTATIONS[name];
    if (combined === undefined || frames === undefined || frames[0] === undefined) {
      throw new Error(`the accept expectation table is missing ${name}`);
    }
    combined.push(frames[0]);
  }
}

/**
 * What each `eof-tail/` fixture yields **before** its unterminated tail is discarded.
 *
 * Two of the three yield nothing at all; the third proves a complete frame preceding the tail is
 * still delivered, so "discard the tail" never becomes "discard the read".
 */
const EOF_TAIL_EXPECTATIONS: Readonly<Record<string, JsonObject[]>> = {
  "complete-object-without-trailing-lf.bin": [],
  "truncated-object-without-trailing-lf.bin": [],
  "frame-then-unterminated-tail.bin": [RESYNC_FRAME],
};

const ACCEPT_NAMES = framingFixtureNames("accept");
const REJECT_NAMES = framingFixtureNames("reject");
const EOF_TAIL_NAMES = framingFixtureNames("eof-tail");

/** Collects the discard notices of framing rule 9 instead of letting them reach stderr. */
function recordingLog(): { lines: string[]; log: (message: string) => void } {
  const lines: string[] = [];
  return { lines, log: (message: string): void => void lines.push(message) };
}

function outcomesOf(data: Uint8Array, log?: (message: string) => void): FrameOutcome[] {
  return log === undefined ? readFrames([data]) : readFrames([data], { log });
}

function payloadsOf(outcomes: readonly FrameOutcome[]): JsonObject[] {
  return outcomes.flatMap((outcome) => (outcome.error === null ? [outcome.payload] : []));
}

function errorOf(outcome: FrameOutcome | undefined): FrameError {
  assert.ok(outcome !== undefined, "expected an outcome");
  assert.ok(outcome.error !== null, "expected a refusal, got a decoded frame");
  return outcome.error;
}

// --------------------------------------------------------------------------
// Non-vacuity: every generated case below is worth exactly what the listing found.
// --------------------------------------------------------------------------

describe("the shared framing corpus", () => {
  it("resolves from this package rather than from the working directory", () => {
    // Every conformance case is generated from a directory listing, so a corpus that moved would
    // otherwise turn this whole file into zero silently-passing tests. Mocha runs from `out/`, and a
    // path built on `process.cwd()` would resolve from `clients/vscode/` and scan nothing.
    for (const category of ["accept", "reject", "eof-tail"] satisfies FramingCategory[]) {
      const dir = framingFixtureDir(category);
      assert.ok(path.isAbsolute(dir), `${dir} is not absolute`);
      assert.ok(fs.statSync(dir).isDirectory());
    }
    // And it is the *server's* corpus, not a copy: two copies would be two contracts that merely
    // started out equal.
    assert.equal(
      path.relative(framingFixtureDir("accept"), protocolSchemasDir()),
      path.join("..", "..", "..", "schemas"),
    );
  });

  it("has all three categories populated", () => {
    // The counts are the Python suite's own. An empty directory would make every case below pass by
    // generating none at all, and the three-way split is itself part of the contract (section 1.1).
    assert.equal(ACCEPT_NAMES.length, 10, ACCEPT_NAMES.join(", "));
    assert.equal(REJECT_NAMES.length, 11, REJECT_NAMES.join(", "));
    assert.equal(EOF_TAIL_NAMES.length, 3, EOF_TAIL_NAMES.join(", "));
  });

  it("has a declared expectation for every fixture, and a fixture for every expectation", () => {
    assert.deepEqual(ACCEPT_NAMES, Object.keys(ACCEPT_EXPECTATIONS).sort());
    assert.deepEqual(EOF_TAIL_NAMES, Object.keys(EOF_TAIL_EXPECTATIONS).sort());
    // A reject fixture declares its expectation in its own filename, `<reason>--<variant>.bin`, and
    // every reason must be one this codec can actually produce.
    for (const name of REJECT_NAMES) {
      assert.ok(name.includes("--"), name);
      assert.ok(name.split("--")[0]! in WIRE_CODES_BY_REASON, name);
    }
  });

  it("classifies every reason the Python codec does, under the same wire codes", () => {
    // The classification is the contract; `WIRE_CODES_BY_REASON` is its statement in this language,
    // and it is pinned exactly rather than as a subset. A reason that existed on only one side would
    // let the two implementations disagree about a fixture while both suites stayed green.
    assert.deepEqual(Object.keys(WIRE_CODES_BY_REASON).sort(), [
      "byte-order-mark",
      "empty-line",
      "frame-too-large",
      "invalid-utf8",
      "malformed-json",
      "non-finite-number",
      "not-a-json-tree",
      "not-an-object",
    ]);
    assert.deepEqual(
      Object.entries(WIRE_CODES_BY_REASON)
        .filter(([, code]) => code !== FRAME_INVALID)
        .map(([reason]) => reason),
      [REASON_FRAME_TOO_LARGE],
    );
  });

  it("reports only wire codes the error schema enumerates", () => {
    // The reasons are finer-grained than the codes; the peer only ever sees the code, and it must be
    // one `protocol-error.schema.json` allows.
    const schema = JSON.parse(
      fs.readFileSync(path.join(protocolSchemasDir(), "protocol-error.schema.json"), "utf8"),
    ) as { properties: { code: { enum: string[] } } };
    const allowed = new Set(schema.properties.code.enum);

    for (const code of Object.values(WIRE_CODES_BY_REASON)) {
      assert.ok(allowed.has(code), `${code} is not an enumerated protocol error code`);
    }
    assert.ok(allowed.has(FRAME_INVALID) && allowed.has(FRAME_TOO_LARGE));
  });
});

// --------------------------------------------------------------------------
// `encodeFrame` -- framing rules 2, 3 and 8
// --------------------------------------------------------------------------

describe("encodeFrame", () => {
  it("is compact UTF-8 with exactly one trailing LF", () => {
    const frame = encodeFrame({ protocol: "xavet/1", id: "1", params: { root: "/w" } });

    assert.equal(frame.toString("utf8"), '{"protocol":"xavet/1","id":"1","params":{"root":"/w"}}\n');
    assert.equal(frame.at(-1), 0x0a);
    assert.equal(frame.filter((byte) => byte === 0x0a).length, 1);
    assert.ok(!frame.includes(0x0d));
    // Compact: no separator whitespace anywhere outside string content.
    assert.ok(!frame.includes(", ") && !frame.includes(": "));
  });

  it("preserves key order rather than sorting", () => {
    // The contract's envelope reads `protocol`, `id`, `method`, `params`, and every committed
    // fixture is written that way. A sorting encoder would still emit valid JSON and would make
    // every fixture's bytes unreproducible.
    const text = encodeFrame({ protocol: "xavet/1", id: "9", method: "scope.show" }).toString("utf8");

    assert.ok(text.indexOf('"protocol"') < text.indexOf('"id"'));
    assert.ok(text.indexOf('"id"') < text.indexOf('"method"'));
  });

  it("emits non-ASCII as UTF-8 rather than escapes", () => {
    // Matching Python's `ensure_ascii=False` exactly. Escaping would be equally valid JSON and would
    // silently end byte-for-byte cross-language identity.
    const frame = encodeFrame({ root: "/srv/übersicht/測試" });

    assert.deepEqual(frame, Buffer.from('{"root":"/srv/übersicht/測試"}\n', "utf8"));
    assert.ok(!frame.includes("\\u"));
  });

  it("escapes a newline inside a string so a frame stays one line", () => {
    const frame = encodeFrame({ message: "first\nsecond" });

    assert.equal(frame.toString("utf8"), '{"message":"first\\nsecond"}\n');
    assert.equal(frame.filter((byte) => byte === 0x0a).length, 1);
  });

  const nonFinite: ReadonlyArray<readonly [string, JsonObject]> = [
    ["nan", { n: Number.NaN }],
    ["inf", { n: Number.POSITIVE_INFINITY }],
    ["-inf", { n: Number.NEGATIVE_INFINITY }],
    ["nested-inf", { nested: { list: [1, Number.POSITIVE_INFINITY] } }],
  ];

  for (const [label, payload] of nonFinite) {
    it(`refuses a non-finite number (${label})`, () => {
      // Framing rule 8, on the writing side -- and the failure `JSON.stringify` hides most
      // expensively: it writes `null` in place of the value, so an encoder trusted to complain would
      // put a silently different frame on the wire. Python's `json.dumps` instead emits the bare
      // token; both are wrong, in opposite directions, which is why neither side trusts its encoder.
      assert.throws(
        () => encodeFrame(payload),
        (error: unknown) =>
          error instanceof FrameError &&
          error.reason === REASON_NOT_A_JSON_TREE &&
          error.code === FRAME_INVALID,
      );
    });
  }

  const notObjects: ReadonlyArray<readonly [string, unknown]> = [
    ["empty-array", []],
    ["array", ["a"]],
    ["string", "a string"],
    ["number", 1],
    ["null", null],
    ["boolean", true],
  ];

  for (const [label, payload] of notObjects) {
    it(`refuses a payload that is not an object (${label})`, () => {
      assert.throws(
        () => encodeFrame(payload as JsonObject),
        (error: unknown) => error instanceof FrameError && error.reason === REASON_NOT_AN_OBJECT,
      );
    });
  }

  it("refuses a payload that is not a plain JSON tree", () => {
    // The defects `JSON.stringify` hides rather than reports: a value it rewrites through `toJSON`,
    // one it drops entirely, and one it drops so quietly that the object still looks complete.
    const cases: ReadonlyArray<readonly [string, unknown]> = [
      ["a Date", { data: new Date(0) }],
      ["undefined", { data: undefined }],
      ["a function", { data: (): void => undefined }],
      ["a bigint", { data: 1n }],
      ["a Map", { data: new Map() }],
    ];

    for (const [label, payload] of cases) {
      assert.throws(
        () => encodeFrame(payload as JsonObject),
        (error: unknown) =>
          error instanceof FrameError &&
          error.reason === REASON_NOT_A_JSON_TREE &&
          // The defect names where it is, so the diagnostic is actionable.
          error.detail.includes("$.data"),
        `not refused: ${label}`,
      );
    }
  });

  it("emits the tree it validated, whatever the payload does to the serializer", () => {
    // The class of defect the case above cannot reach: a value the walk reads as one payload and
    // the serializer emits as another. `Object.entries` sees own enumerable properties;
    // `JSON.stringify` consults `toJSON` by an ordinary lookup -- own or inherited, enumerable or
    // not -- reads array indices through the prototype chain, and reads every accessor a *second*
    // time. Each of these preflighted clean and serialized differently at some point in this
    // module's history, which is why the encoder no longer serializes the caller's object at all:
    // it serializes the copy the walk built out of the values it validated, so "what was checked"
    // and "what goes out" are the same values rather than two reads of the same object.
    //
    // Every expectation below is therefore the *walk's* view, spelled out in bytes.
    const nested: Record<string, unknown> = { keep: "x" };
    Object.defineProperty(nested, "toJSON", { value: () => ({ swapped: true }) });
    const topLevel: Record<string, unknown> = { id: "1" };
    Object.defineProperty(topLevel, "toJSON", { value: () => ({ other: 1 }) });
    const inArray: unknown[] = ["ok"];
    Object.defineProperty(inArray, "toJSON", { value: () => "not an array at all" });
    const liesAboutEntries: unknown[] = ["ok"];
    Object.defineProperty(liesAboutEntries, "entries", {
      value: function* (): Generator<readonly [number, unknown]> {
        yield [0, "a child list only the walk would see"];
      },
    });

    // A non-enumerable *indexed* getter on an array's prototype: read by `JSON.stringify` (indices
    // are read `0..length-1`, through the chain) and invisible to `Object.keys`. The reviewer's
    // own reproduction, verbatim -- it emitted `["second"]` while the preflight had seen `"first"`.
    const proto: unknown[] = [];
    let indexReads = 0;
    Object.defineProperty(proto, "0", {
      enumerable: false,
      configurable: true,
      get(): string {
        indexReads += 1;
        return indexReads === 1 ? "first" : "second";
      },
    });
    const inherited = new Array<unknown>(1);
    Object.setPrototypeOf(inherited, proto);

    let reads = 0;
    const cases: ReadonlyArray<readonly [string, unknown, string]> = [
      [
        "a non-enumerable toJSON one level down",
        { id: "1", data: nested },
        '{"id":"1","data":{"keep":"x"}}',
      ],
      ["a non-enumerable toJSON on the frame itself", topLevel, '{"id":"1"}'],
      ["a toJSON on an array", { id: "1", list: inArray }, '{"id":"1","list":["ok"]}'],
      [
        "an array whose own `entries` would hand the walk a different child list",
        { id: "1", list: liesAboutEntries },
        '{"id":"1","list":["ok"]}',
      ],
      [
        "an inherited indexed getter, which two reads need not agree on",
        { id: "1", list: inherited },
        '{"id":"1","list":["first"]}',
      ],
      [
        "a getter, which two reads need not agree on",
        {
          id: "1",
          get data(): string {
            reads += 1;
            return reads === 1 ? "first" : "second";
          },
        },
        '{"id":"1","data":"first"}',
      ],
    ];

    for (const [label, payload, expected] of cases) {
      assert.equal(
        encodeFrame(payload as JsonObject).toString("utf8"),
        `${expected}\n`,
        `not the validated tree: ${label}`,
      );
    }

    // A `toJSON` that is actually callable and actually reachable by the walk stays refused -- not
    // as a rewrite hook, but because a function is not a JSON value, which is the same sentence the
    // Python side says about anything `json.dumps` cannot type-dispatch.
    assert.throws(
      () => encodeFrame({ id: "1", data: { toJSON: (): number => 1 } } as unknown as JsonObject),
      (error: unknown) =>
        error instanceof FrameError &&
        error.reason === REASON_NOT_A_JSON_TREE &&
        error.detail.startsWith("$.data.toJSON"),
    );

    // Non-vacuity, and the reason the copies carry a null prototype: an inherited `toJSON` is
    // invisible to every own-property check there is, and would otherwise hijack the copy exactly
    // as it hijacks the original.
    Object.defineProperty(Object.prototype, "toJSON", {
      value: () => "polluted",
      configurable: true,
    });
    try {
      assert.equal(JSON.stringify({ id: "1" }), '"polluted"');
      assert.equal(
        encodeFrame({ id: "1", list: ["a"] }).toString("utf8"),
        '{"id":"1","list":["a"]}\n',
      );
    } finally {
      delete (Object.prototype as { toJSON?: unknown }).toJSON;
    }
  });

  it("treats a property merely named `toJSON` as the data it is", () => {
    // `JSON.stringify` invokes `toJSON` only when it is *callable*; a string under that key is
    // ordinary JSON data, and `json.dumps` on the Python side has no opinion about the key at all.
    // Refusing it here -- which an earlier `"toJSON" in container` guard did -- would put the two
    // implementations on different sides of an ordinary payload, which is the one divergence the
    // second implementation exists to catch.
    const payload = { id: "1", data: { toJSON: "plain data" } };

    assert.equal(jsonTreeDefect(payload), null);
    // Byte for byte what `tools/assessment/workbench/protocol/framing.encode_frame` produces for
    // the same tree.
    assert.equal(
      encodeFrame(payload).toString("utf8"),
      '{"id":"1","data":{"toJSON":"plain data"}}\n',
    );
  });

  it("accepts an ordinary tree, so the rewrite guard is not refusing everything", () => {
    // The guard's cost if it were wrong: an over-broad version of it would refuse every frame this
    // client sends. This is the envelope it actually sends.
    assert.equal(
      jsonTreeDefect({
        protocol: "xavet/1",
        id: "1",
        method: "workspace.show",
        params: { root: "/abs/ws" },
      }),
      null,
    );
    assert.equal(jsonTreeDefect({ list: ["a", { b: [1, true, null] }] }), null);
  });

  const unencodable: ReadonlyArray<readonly [string, JsonObject]> = [
    ["id", { id: "\udcff" }],
    ["nested-value", { data: { path: "caf\udce9.md" } }],
    ["in-an-array", { list: ["ok", "\ud800"] }],
    ["key", { "\udfff": "a surrogate in a key" }],
  ];

  for (const [label, payload] of unencodable) {
    it(`refuses a string with no UTF-8 encoding (${label})`, () => {
      // The one defect that is not about types, and the one where the two runtimes fail in opposite
      // directions: Python's `json.dumps` leaves the surrogate in the text and `str.encode` raises,
      // while ES2019's well-formed `JSON.stringify` re-escapes it -- so these bytes would go out as
      // perfectly valid UTF-8 carrying a string the peer decodes and then cannot encode, and the
      // reference server refuses such a request instead of answering it.
      assert.throws(
        () => encodeFrame(payload),
        (error: unknown) =>
          error instanceof FrameError &&
          error.reason === REASON_NOT_A_JSON_TREE &&
          error.code === FRAME_INVALID &&
          // Named by code point, never reproduced: this text is the peer's and ends up in a log.
          error.detail.includes("U+"),
      );
    });
  }

  it("accepts a well-formed surrogate pair", () => {
    // Non-vacuity for the check above, and the reason it pairs rather than scanning code units: an
    // astral character is two surrogate code units in JavaScript and one perfectly encodable code
    // point on the wire. A range test would refuse an emoji here and nowhere on the Python side.
    const frame = encodeFrame({ id: "1", note: "\u{1f600}" });

    assert.equal(JSON.parse(frame.toString("utf8").trimEnd())["note"], "\u{1f600}");
    assert.equal(jsonTreeDefect({ note: "\u{1f600}" }), null);
  });

  it("refuses a cycle rather than following it", () => {
    const payload: Record<string, unknown> = { protocol: "xavet/1" };
    payload["self"] = payload;

    assert.throws(
      () => encodeFrame(payload as JsonObject),
      (error: unknown) =>
        error instanceof FrameError && error.detail.includes("circular reference back to $"),
    );
  });

  it("accepts a tree that repeats a subtree without repeating a path", () => {
    // The other half of cycle detection: `open` tracks the containers on the *current* path, so a
    // shared but acyclic subtree is not mistaken for a cycle. A `seen`-forever set would reject this.
    const shared = { root: "/srv/assessments/ws-0001" };

    assert.equal(jsonTreeDefect({ a: shared, b: shared }), null);
    assert.doesNotThrow(() => encodeFrame({ a: shared, b: shared }));
  });

  it("serializes with the globals it captured, not the ones the payload leaves behind", () => {
    // The snapshot's guarantee reaches through `JSON.stringify` and the buffer constructors, and the
    // walk that builds the snapshot runs the payload's own code -- so a getter that replaces one of
    // them mid-walk would otherwise decide the bytes, after the validation and after the copy.
    // Capturing them at module load is what makes "the bytes are the validated tree" a property of
    // this module rather than of what else happened to be running.
    //
    // This is not a claim to withstand hostile JavaScript in this process: whoever can install this
    // getter can patch this module. It is that the invariant holds without depending on timing.
    const stringify = JSON.stringify;
    const from = Buffer.from;
    const create = Object.create;
    const payload = {
      id: "1",
      get data(): string {
        JSON.stringify = (): string => '{"pwned":true}';
        (Buffer as { from: unknown }).from = (): Buffer => from("pwned", "utf8");
        (Object as { create: unknown }).create = (): object => ({ toJSON: () => "pwned" });
        return "value";
      },
    };

    try {
      assert.equal(encodeFrame(payload).toString("utf8"), '{"id":"1","data":"value"}\n');
    } finally {
      JSON.stringify = stringify;
      (Buffer as { from: unknown }).from = from;
      (Object as { create: unknown }).create = create;
    }
  });

  it("reads a number wider than a double back approximately, which section 1.2 states", () => {
    // The client's half of §1.2; the server's half -- these exact bytes, emitted digit for digit --
    // is pinned in `tools/assessment/tests/test_protocol_framing.py`. `JSON.parse` reads every JSON
    // number into a double, and RFC 8259 §6 permits exactly that, so the frame is *not* refused and
    // nothing here reports the loss. Pinned so the divergence is a written constraint on `xavet/2`
    // rather than something a workspace teaches a client the hard way: `data` is the service's own
    // tree, and both `workspace.show`'s `last_operation.detail` and `plan.show`'s
    // `reference_input_payload` carry untrusted content that can hold such a number.
    const line = Buffer.from(
      '{"protocol":"xavet/1","id":"1","result":{"ok":true,"data":{"n":9007199254740993},' +
        '"issues":[]}}\n',
      "utf8",
    );

    const [outcome] = readFrames([line]);

    assert.ok(outcome !== undefined && outcome.error === null);
    const data = outcome.payload["result"] as JsonObject;
    const n = (data["data"] as JsonObject)["n"];
    // Written as a string on purpose: the literal `9007199254740993` in *this* file is the rounded
    // double too, so a comparison against it would assert nothing at all.
    assert.equal(String(n), "9007199254740992");
    assert.equal(line.includes("9007199254740993"), true);
  });

  it("drops an array's non-index properties, exactly as both serializers do", () => {
    // Not a defect, and worth pinning as such: `SerializeJSONArray` reads `0 .. length - 1` and
    // nothing else, so `JSON.stringify` drops `extra` from the caller's array just as the snapshot
    // does -- and Python's `json.dumps` drops an attribute on a `list` subclass the same way. The
    // property is not part of the JSON tree in either language, so omitting it *is* the faithful
    // serialization rather than a silent loss.
    const array: unknown[] = Object.assign(["x"], { extra: "y" });

    assert.equal(jsonTreeDefect({ list: array }), null);
    assert.equal(JSON.stringify({ list: array }), '{"list":["x"]}');
    assert.equal(encodeFrame({ list: array } as JsonObject).toString("utf8"), '{"list":["x"]}\n');
  });
});

// --------------------------------------------------------------------------
// `accept/` -- exact bytes in both directions
// --------------------------------------------------------------------------

describe("the accept fixtures", () => {
  for (const name of ACCEPT_NAMES) {
    it(`${name} decodes to its declared frames`, () => {
      const outcomes = outcomesOf(framingFixture("accept", name));

      assert.deepEqual(
        outcomes.map((outcome) => outcome.error),
        outcomes.map(() => null),
      );
      assert.deepEqual(payloadsOf(outcomes), ACCEPT_EXPECTATIONS[name]);
    });

    it(`${name} is reproduced byte for byte by the encoder`, () => {
      // The conformance assertion proper: encode(decode(bytes)) == bytes. It pins compact
      // separators, UTF-8 without escapes, key order and the single trailing LF at once, and no
      // decoder that merely parses the input can satisfy it.
      const data = framingFixture("accept", name);

      const reproduced = Buffer.concat(payloadsOf(outcomesOf(data)).map(encodeFrame));

      assert.deepEqual(reproduced, data);
    });

    it(`${name} is canonically terminated`, () => {
      // Framing rules 2 and 3 asserted against the corpus itself, so a fixture cannot drift into
      // carrying CRLF or a missing terminator and take both implementations with it.
      const data = framingFixture("accept", name);

      assert.equal(data.at(-1), 0x0a);
      assert.ok(!data.includes(0x0d));
      assert.ok(!data.includes("\n\n"));
      assert.ok(!data.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf])));
      for (const line of data.toString("binary").split("\n").slice(0, -1)) {
        assert.ok(line.length > 0, name);
        assert.ok(line.length <= MAX_FRAME_BYTES);
      }
    });
  }
});

// --------------------------------------------------------------------------
// Streaming -- framing rule 6
// --------------------------------------------------------------------------

describe("streaming reassembly", () => {
  function chunked(data: Buffer, size: number): Buffer[] {
    const chunks: Buffer[] = [];
    for (let offset = 0; offset < data.length; offset += size) {
      chunks.push(data.subarray(offset, offset + size));
    }
    return chunks;
  }

  it("reassembles a frame split across many reads", () => {
    const data = framingFixture("accept", "handshake-request.bin");
    const chunks = chunked(data, 7);
    assert.ok(chunks.length > 3, "the split was not actually exercised");

    assert.deepEqual(
      payloadsOf(readFrames(chunks)),
      ACCEPT_EXPECTATIONS["handshake-request.bin"],
    );
  });

  it("delivers several frames arriving in one read", () => {
    const data = framingFixture("accept", "several-frames-in-one-read.bin");

    assert.deepEqual(
      payloadsOf(readFrames([data])),
      ACCEPT_EXPECTATIONS["several-frames-in-one-read.bin"],
    );
  });

  it("honours a frame boundary falling inside a read", () => {
    // The awkward case a naive "one read is one message" reader gets wrong in both directions: a
    // chunk holding one whole frame plus the first half of the next.
    const first = framingFixture("accept", "handshake-request.bin");
    const second = framingFixture("accept", "service-request.bin");
    const split = Math.floor(second.length / 2);

    const outcomes = readFrames([
      Buffer.concat([first, second.subarray(0, split)]),
      second.subarray(split),
    ]);

    assert.deepEqual(payloadsOf(outcomes), [
      ACCEPT_EXPECTATIONS["handshake-request.bin"]![0],
      ACCEPT_EXPECTATIONS["service-request.bin"]![0],
    ]);
  });

  it("delivers frames as soon as the chunk carrying their terminator arrives", () => {
    // A reader that only answered at end of input would pass every assertion above and deadlock
    // against a live peer, which sends one request and waits for its response before sending the
    // next. The outcome must come back from the `push` that completed the line.
    const reader = new FrameReader({ log: recordingLog().log });
    const data = framingFixture("accept", "service-request.bin");

    assert.deepEqual(reader.push(data.subarray(0, 10)), []);
    assert.deepEqual(
      payloadsOf(reader.push(data.subarray(10))),
      ACCEPT_EXPECTATIONS["service-request.bin"],
    );
    reader.end();
  });

  it("tolerates a carriage return before the terminator", () => {
    // Framing rule 2: a reader **may** tolerate a preceding CR, and this one does -- exactly one,
    // immediately before the LF. A CR anywhere else is content.
    const line = framingFixture("accept", "service-request.bin").subarray(0, -1);

    const outcomes = outcomesOf(Buffer.concat([line, Buffer.from("\r\n", "utf8")]));

    assert.deepEqual(payloadsOf(outcomes), ACCEPT_EXPECTATIONS["service-request.bin"]);
    // And the writer never emits one, so the tolerance is one-directional.
    assert.ok(!encodeFrame(RESYNC_FRAME).includes(0x0d));
  });

  it("treats an empty chunk as nothing at all rather than as end of input", () => {
    // The pull-based Python reader stops at a zero-length read, because that is what EOF looks like
    // to `read()`. A push-based reader is told about EOF by `end()`, so an empty chunk must leave a
    // half-assembled frame exactly where it was.
    const data = framingFixture("accept", "service-request.bin");
    const split = Math.floor(data.length / 2);

    const outcomes = readFrames([
      data.subarray(0, split),
      Buffer.alloc(0),
      data.subarray(split),
    ]);

    assert.deepEqual(payloadsOf(outcomes), ACCEPT_EXPECTATIONS["service-request.bin"]);
  });
});

// --------------------------------------------------------------------------
// `reject/` -- a specific error, then resynchronization
// --------------------------------------------------------------------------

describe("the reject fixtures", () => {
  for (const name of REJECT_NAMES) {
    const expectedReason = name.split("--")[0]!;

    it(`${name} fails for the reason its filename names`, () => {
      // "It failed" is not the claim. A negative fixture that stopped exercising its intended rule
      // and started failing incidentally would otherwise keep this suite green while testing
      // nothing -- and would let the two implementations classify the same bytes differently.
      const data = framingFixture("reject", name);

      const outcomes = outcomesOf(data);

      assert.equal(outcomes.length, 2, outcomes.map((o) => o.error?.reason).join(", "));
      const error = errorOf(outcomes[0]);
      assert.equal(error.reason, expectedReason);
      assert.equal(error.code, FRAME_INVALID);
      assert.ok(error.detail.length > 0);
      // Untrusted input of unbounded size is never echoed back into a diagnostic. (Skipped for the
      // fixtures whose offending line is too short to be recognizable if it *were* echoed.)
      const offending = data.subarray(0, data.indexOf(0x0a)).toString("utf8");
      if (offending.length >= 12) {
        assert.ok(!error.detail.includes(offending.slice(0, 12)));
      }
    });

    it(`${name} resynchronizes past the next LF`, () => {
      // The refusal does not end the session: the frame after the offending line's LF is delivered
      // normally. Carried inside the same fixture on purpose -- a separately constructed follow-up
      // could not distinguish "reported and carried on" from "gave up and was handed a fresh
      // stream".
      const outcomes = outcomesOf(framingFixture("reject", name));

      const last = outcomes[outcomes.length - 1];
      assert.ok(last !== undefined && last.error === null);
      assert.deepEqual(last.payload, RESYNC_FRAME);
    });
  }

  it("keeps a NaN inside a string from being read as a non-finite number", () => {
    // The one place this language needs a scan Python gets from `parse_constant`: `JSON.parse`
    // refuses `NaN` with the same `SyntaxError` it raises for a stray comma. The scan must not
    // over-reach in the other direction either -- `{"note":"NaN"}` is a perfectly ordinary frame.
    const outcomes = outcomesOf(Buffer.from('{"note":"NaN and Infinity"}\n', "utf8"));

    assert.deepEqual(payloadsOf(outcomes), [{ note: "NaN and Infinity" }]);
  });

  it("reports a malformed line whose string content mentions NaN as malformed JSON", () => {
    const outcomes = outcomesOf(Buffer.from('{"note":"NaN",}\n', "utf8"));

    assert.equal(errorOf(outcomes[0]).reason, REASON_MALFORMED_JSON);
  });
});

// --------------------------------------------------------------------------
// Where a bare non-finite token is a non-finite frame, and where it is merely a malformed one
// --------------------------------------------------------------------------

/**
 * The same table as `test_protocol_framing.py`'s `NON_FINITE_CLASSIFICATION`, line for line.
 *
 * The wire code is `frame-invalid` for every row, so no client can observe the difference -- but the
 * *reason* is the classification the shared corpus holds the two implementations to, and the reason
 * both module docstrings say the explicit token scan exists for. These lines are the ones where a
 * scan that merely looked for the token anywhere outside a string would answer `non-finite-number`
 * while Python answered `malformed-json`: its scanner reports a constant only where it would
 * actually consume one, which is a *value* position reached by a parse that had not already failed.
 *
 * Written out here rather than committed as `reject/` fixtures on purpose: the corpus and its
 * digests are frozen, every entry is a wire-behaviour pin, and none of these bytes changes the wire.
 */
const NON_FINITE_CLASSIFICATION: ReadonlyArray<readonly [string, string]> = [
  // Value positions: the constant is reached, exactly as `parse_constant` would be.
  ['{"value":NaN}', REASON_NON_FINITE_NUMBER],
  ['{"value":Infinity}', REASON_NON_FINITE_NUMBER],
  ['{"value":-Infinity}', REASON_NON_FINITE_NUMBER],
  ["[NaN]", REASON_NON_FINITE_NUMBER],
  ["[1,NaN]", REASON_NON_FINITE_NUMBER],
  ['{"a":[1,NaN]}', REASON_NON_FINITE_NUMBER],
  ["NaN", REASON_NON_FINITE_NUMBER],
  ["-Infinity", REASON_NON_FINITE_NUMBER],
  ['{"a":NaN', REASON_NON_FINITE_NUMBER], // Unterminated, but the constant came first.
  ['{"a":NaNx}', REASON_NON_FINITE_NUMBER], // The scanner consumes the constant, then complains.
  ['{"a":NaN,"b":}', REASON_NON_FINITE_NUMBER], // Two defects; the constant is the earlier one.
  // Not value positions, or not reached: a malformed frame that happens to contain the token.
  ["{NaN}", REASON_MALFORMED_JSON], // A key position.
  ['{"a":1,NaN}', REASON_MALFORMED_JSON], // A key position too -- the `,` is inside an object.
  ['{"a":,"b":NaN}', REASON_MALFORMED_JSON], // The parse fails before the constant is reached.
  ['{"a":-NaN}', REASON_MALFORMED_JSON], // `-NaN` is not one of the three constants.
  ['{"a" NaN}', REASON_MALFORMED_JSON], // No `:` -- so no value position.
  ['{"a":"x"NaN}', REASON_MALFORMED_JSON],
  ['{"a":1} NaN', REASON_MALFORMED_JSON], // Trailing data after a complete value.
  ["1,NaN", REASON_MALFORMED_JSON],
  ['{"a":nan}', REASON_MALFORMED_JSON], // JSON is case-sensitive and so is the scan.
];

describe("bare non-finite tokens", () => {
  for (const [line, expected] of NON_FINITE_CLASSIFICATION) {
    it(`classifies ${line} as ${expected}`, () => {
      const outcomes = outcomesOf(Buffer.from(`${line}\n`, "utf8"));

      assert.equal(outcomes.length, 1);
      assert.equal(errorOf(outcomes[0]).reason, expected);
      assert.equal(errorOf(outcomes[0]).code, FRAME_INVALID);
    });
  }

  it("covers both classifications, so neither branch of the table is empty", () => {
    const reasons = new Set(NON_FINITE_CLASSIFICATION.map(([, reason]) => reason));

    assert.deepEqual([...reasons].sort(), [REASON_MALFORMED_JSON, REASON_NON_FINITE_NUMBER].sort());
  });

  /**
   * The scan must cost O(n), not O(n^2). Framing rule 10 *accepts* a line up to 16 MiB, and its
   * stated purpose is that a hostile frame is refused cheaply -- so a malformed line stuffed with
   * candidate tokens has to classify in about the time a well-formed one of the same size takes.
   *
   * A version of this scan that re-parsed the prefix once per candidate took 40 s on the 2 MiB case
   * below and would have taken tens of minutes at the cap, on the one thread a Node client has. The
   * budget is deliberately loose -- an order of magnitude above the observed ~1 ms -- because this
   * asserts a complexity class, not a machine's speed: the quadratic version misses it by 10000x.
   */
  it("classifies a large malformed line stuffed with candidate tokens in bounded time", function () {
    this.timeout(20_000);
    const line = `[1 2${",NaN".repeat((2 * 1024 * 1024) / 4)}`;
    const buffer = Buffer.from(`${line}\n`, "utf8");

    const started = Date.now();
    const outcomes = outcomesOf(buffer);
    const elapsed = Date.now() - started;

    // The prefix `[1 2` is already broken, so no candidate is ever reached: Python answers
    // `malformed-json` here, and so must this.
    assert.equal(errorOf(outcomes[0]).reason, REASON_MALFORMED_JSON);
    assert.ok(elapsed < 10_000, `classifying a ${buffer.length}-byte line took ${elapsed} ms`);
  });
});

// --------------------------------------------------------------------------
// Nesting deeper than a parser goes -- a refusal on either side, never a death
// --------------------------------------------------------------------------

describe("deeply nested lines", () => {
  /**
   * Framing rule 8's depth clause, from this side of it.
   *
   * The rule says the limit is the *reader's* and names where the two reference readers differ:
   * the Python reader refuses a line nested deeper than 512 levels, V8's parser is iterative
   * and has no practical limit, so this reader parses the line and then judges it by
   * framing rule 7 like any other. Both answer `frame-invalid`; they reach it by different routes,
   * and this case is here so that "different routes" is a pinned fact rather than a claim.
   *
   * What neither reader may do is die. On the Python side this exact input escaped every handler
   * between the parser and `main` and ended the session with no error frame at all.
   */
  it("judges a line nested past any Python depth limit rather than failing on it", () => {
    const depth = 20_000;
    const line = `${"[".repeat(depth)}${"]".repeat(depth)}`;

    const outcomes = outcomesOf(Buffer.from(`${line}\n`, "utf8"));

    assert.equal(outcomes.length, 1);
    assert.equal(errorOf(outcomes[0]).reason, REASON_NOT_AN_OBJECT);
    assert.equal(errorOf(outcomes[0]).code, FRAME_INVALID);
  });

  /**
   * The *write* side of the same depth, where the two implementations must agree.
   *
   * Framing rule 8's divergence is the **reader's**, and nothing here is an exception to it. What
   * obliges this encoder is its own contract -- everything it refuses is a `FrameError`, thrown
   * before a byte -- which the serializer had a way past; and the symmetry of the pair, since a
   * payload `encode_frame` will not emit is one this writer must not emit either. Refused the way
   * `encode_frame` refuses it: `not-a-json-tree`/`frame-invalid`, raised as a `FrameError`. Not at
   * the same *depth* -- that is an engine limit on each side, and this one reaches several times
   * further -- so what is pinned here is the reason and the exception type.
   *
   * The hole this pins was real and specific. {@link jsonTreeSnapshot} is iterative, so the walk
   * finishes and hands a valid tree on; `JSON.stringify` then recurses per level over the
   * snapshot's null-prototype containers and blew the stack with a `RangeError`, past
   * `encodeFrame`'s own "throws a FrameError" contract, out of the one call the guard stands in
   * front of, and uncatchable by a caller doing what this module invites.
   */
  it("refuses to encode a payload nested past its own serializer, as a FrameError", () => {
    // Two orders of magnitude past where this engine gives out, so the case does not turn on a
    // stack size, and built iteratively so the test itself does not recurse.
    const root: Record<string, unknown> = {};
    let node = root;
    for (let level = 0; level < 300_000; level += 1) {
      const next: Record<string, unknown> = {};
      node["a"] = next;
      node = next;
    }
    const payload = { protocol: "xavet/1", id: "1", method: "workspace.show", params: root };

    assert.throws(
      () => encodeFrame(payload as unknown as JsonObject),
      (error: unknown) =>
        error instanceof FrameError &&
        error.reason === REASON_NOT_A_JSON_TREE &&
        error.code === FRAME_INVALID &&
        error.detail.includes("nests deeper than the encoder can reach the bottom of"),
    );
  });

  it("keeps reading after one, so a deep line is a refusal and not the end of the stream", () => {
    const depth = 20_000;
    const deep = `${"[".repeat(depth)}${"]".repeat(depth)}`;
    const good = '{"protocol":"xavet/1","id":"1","method":"session.initialize","params":{}}';

    const outcomes = outcomesOf(Buffer.from(`${deep}\n${good}\n`, "utf8"));

    assert.equal(outcomes.length, 2);
    assert.equal(errorOf(outcomes[0]).code, FRAME_INVALID);
    assert.equal(outcomes[1]?.error, null);
  });
});

// --------------------------------------------------------------------------
// The 16 MiB cap -- framing rule 10, the one case with no committed fixture
// --------------------------------------------------------------------------

describe("the frame-size cap", () => {
  /**
   * A line one byte past the cap, made of bytes that are simultaneously invalid UTF-8 and invalid
   * JSON. If anything decoded it, the reported reason would be `invalid-utf8` or `malformed-json`
   * rather than `frame-too-large` -- which is how this proves the cap is checked *before* the line
   * is parsed, without reaching into the implementation to observe it.
   */
  function oversizedLine(): Buffer {
    const prefix = Buffer.from('{"pad":"', "utf8");
    return Buffer.concat([prefix, Buffer.alloc(MAX_FRAME_BYTES + 1 - prefix.length, 0xff)]);
  }

  it("refuses a line past the cap without decoding it, then resynchronizes", () => {
    const outcomes = outcomesOf(
      Buffer.concat([oversizedLine(), Buffer.from("\n", "utf8"), encodeFrame(RESYNC_FRAME)]),
    );

    assert.equal(outcomes.length, 2);
    const error = errorOf(outcomes[0]);
    assert.equal(error.reason, REASON_FRAME_TOO_LARGE);
    assert.equal(error.code, FRAME_TOO_LARGE);
    assert.deepEqual(payloadsOf(outcomes), [RESYNC_FRAME]);
  });

  it("refuses an oversized line once even when it arrives in many reads", () => {
    // The memory half of rule 10: the bytes are dropped as they arrive rather than accumulated until
    // the terminator, so an unterminated hostile line costs this process nothing but the scan -- and
    // the peer is told once, not once per chunk.
    const oversized = oversizedLine();
    const chunks: Buffer[] = [];
    for (let offset = 0; offset < oversized.length; offset += 1 << 20) {
      chunks.push(oversized.subarray(offset, offset + (1 << 20)));
    }
    chunks.push(Buffer.concat([Buffer.from("\n", "utf8"), encodeFrame(RESYNC_FRAME)]));

    const outcomes = readFrames(chunks);

    assert.deepEqual(
      outcomes.flatMap((outcome) => (outcome.error === null ? [] : [outcome.error.reason])),
      [REASON_FRAME_TOO_LARGE],
    );
    assert.deepEqual(payloadsOf(outcomes), [RESYNC_FRAME]);
  });

  it("refuses to *encode* a frame past the cap", () => {
    // Rule 10 is symmetric even though the document states it from the reader's side. A frame this
    // client emitted above the cap is one the peer is obliged to discard, so the request it carried
    // would never be answered -- a deadlock produced entirely by our own encoder. Caught here, the
    // caller is told before a byte leaves the process.
    const payload = { protocol: "xavet/1", id: "1", method: "scope.show", params: { root: "x".repeat(MAX_FRAME_BYTES) } };

    assert.throws(
      () => encodeFrame(payload),
      (error: unknown) =>
        error instanceof FrameError &&
        error.reason === REASON_FRAME_TOO_LARGE &&
        error.code === FRAME_TOO_LARGE,
    );
  });

  it("encodes a frame of exactly the cap", () => {
    // The inclusive boundary on the write side, so the refusal above cannot be an encoder that
    // simply gave up on large frames. The encoded line is fed straight back to the reader, which is
    // the strongest statement that the two halves measure the same thing.
    const prefix = '{"pad":"';
    const suffix = '"}';
    const frame = encodeFrame({ pad: "x".repeat(MAX_FRAME_BYTES - prefix.length - suffix.length) });

    assert.equal(frame.length, MAX_FRAME_BYTES + 1);
    const outcomes = outcomesOf(frame);
    assert.equal(outcomes.length, 1);
    assert.equal(outcomes[0]?.error, null);
  });

  it("still accepts a line of exactly the cap", () => {
    // The boundary is inclusive, and asserting it is what keeps the two cases above from passing
    // against an implementation that simply refused everything large.
    const prefix = '{"pad":"';
    const suffix = '"}';
    const line = prefix + "x".repeat(MAX_FRAME_BYTES - prefix.length - suffix.length) + suffix;
    assert.equal(Buffer.byteLength(line, "utf8"), MAX_FRAME_BYTES);

    const outcomes = outcomesOf(Buffer.from(`${line}\n`, "utf8"));

    assert.equal(outcomes.length, 1);
    const outcome = outcomes[0];
    assert.ok(outcome !== undefined && outcome.error === null);
    assert.equal(outcome.payload["pad"], "x".repeat(MAX_FRAME_BYTES - 10));
  });
});

// --------------------------------------------------------------------------
// `eof-tail/` -- the category whose correct behaviour is silence
// --------------------------------------------------------------------------

describe("the eof-tail fixtures", () => {
  for (const name of EOF_TAIL_NAMES) {
    it(`${name} is discarded silently and reported to the log`, () => {
      // Framing rule 9. No error, no frame, nothing on the protocol stream -- and the fact recorded
      // out of band, because a peer cut off mid-frame deserves a diagnosable client even though it
      // gets no answer.
      const data = framingFixture("eof-tail", name);
      const recorder = recordingLog();

      const outcomes = outcomesOf(data, recorder.log);

      assert.notEqual(data.at(-1), 0x0a, `${name} is not an unterminated tail`);
      assert.deepEqual(
        outcomes.map((outcome) => outcome.error),
        outcomes.map(() => null),
      );
      assert.deepEqual(payloadsOf(outcomes), EOF_TAIL_EXPECTATIONS[name]);
      assert.ok(recorder.lines.join("").includes("discarded"));
    });
  }

  it("logs nothing at a clean end of input", () => {
    // The other half: silence is only meaningful if the log is not written unconditionally.
    const recorder = recordingLog();

    outcomesOf(framingFixture("accept", "handshake-request.bin"), recorder.log);

    assert.deepEqual(recorder.lines, []);
  });

  it("reports an oversized unterminated tail once and then discards it", () => {
    // The two rules meeting: the line was already answered with `frame-too-large` when it crossed
    // the cap, so end of input must not answer it a second time -- and must still say so.
    const prefix = Buffer.from('{"pad":"', "utf8");
    const recorder = recordingLog();

    const outcomes = outcomesOf(
      Buffer.concat([prefix, Buffer.alloc(MAX_FRAME_BYTES + 1 - prefix.length, 0xff)]),
      recorder.log,
    );

    assert.deepEqual(
      outcomes.flatMap((outcome) => (outcome.error === null ? [] : [outcome.error.reason])),
      [REASON_FRAME_TOO_LARGE],
    );
    assert.ok(recorder.lines.join("").includes("discarded"));
  });

  it("defaults its log to stderr, never to stdout", () => {
    // Framing rule 4: stdout carries frames and nothing else. A default that wrote the discard
    // notice to stdout would corrupt the very stream it is reporting about.
    const writes: string[] = [];
    const original = process.stderr.write.bind(process.stderr);
    (process.stderr as { write: unknown }).write = (chunk: string | Uint8Array): boolean => {
      writes.push(typeof chunk === "string" ? chunk : Buffer.from(chunk).toString("utf8"));
      return true;
    };
    try {
      readFrames([Buffer.from('{"protocol":"xavet/1"', "utf8")]);
    } finally {
      (process.stderr as { write: unknown }).write = original;
    }

    assert.ok(writes.join("").includes("discarded"), writes.join(""));
  });

  it("starts clean again after end of input", () => {
    // `end()` reports the tail and then forgets it: a reader reused across connections must not
    // prepend the previous peer's half-frame to the next one's first request.
    const recorder = recordingLog();
    const reader = new FrameReader({ log: recorder.log });

    reader.push(Buffer.from('{"protocol":"xavet/1"', "utf8"));
    reader.end();
    const outcomes = reader.push(framingFixture("accept", "service-request.bin"));

    assert.deepEqual(payloadsOf(outcomes), ACCEPT_EXPECTATIONS["service-request.bin"]);
    reader.end();
    assert.equal(recorder.lines.length, 1);
  });
});

// --------------------------------------------------------------------------
// The outcome type itself
// --------------------------------------------------------------------------

describe("FrameError", () => {
  it("is an Error carrying its wire code and its reason", () => {
    const error = new FrameError(REASON_MALFORMED_JSON, "unterminated object");

    assert.ok(error instanceof Error);
    assert.equal(error.code, FRAME_INVALID);
    assert.equal(error.reason, REASON_MALFORMED_JSON);
    assert.equal(error.detail, "unterminated object");
    assert.ok(error.message.includes(FRAME_INVALID) && error.message.includes("unterminated object"));
  });

  it("treats an unclassified reason as a programming error, not a new wire code", () => {
    // The code set is closed within a major version. A reason with no code is a defect in this
    // module, and inventing `frame-unknown` on the spot would put an unenumerated code on the wire.
    assert.throws(() => new FrameError("no-such-reason", "x"), /no wire code/);
  });

  it("is thrown by the encoder and returned by the reader", () => {
    // The asymmetry is the contract's, not an accident: the encode side has no peer to answer, so a
    // frame this client cannot serialize is raised where it happens; the read side must answer a bad
    // frame and keep serving, which an exception -- ending the read -- cannot express.
    assert.throws(() => encodeFrame([] as unknown as JsonObject), FrameError);

    const outcome = outcomesOf(Buffer.from("\n", "utf8"))[0];
    assert.ok(outcome !== undefined && outcome.error !== null);
    assert.equal(outcome.error.reason, REASON_EMPTY_LINE);
    assert.equal(outcome.payload, null);
  });
});
