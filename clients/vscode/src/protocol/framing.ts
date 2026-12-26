/**
 * The NDJSON framing codec -- the byte contract, client side.
 *
 * This is the *second* implementation of `tools/assessment/workbench/protocol/framing.py`, and its
 * only reason to exist is that a contract frozen without an independent consumer is a contract that
 * is merely self-consistent. Both implementations are driven by the **same committed fixtures**
 * under `tools/assessment/workbench/protocol/fixtures/framing/`, so "the two agree" is an assertion
 * about bytes rather than about two readings of one prose document.
 *
 * Everything the Python module says about the shape of the problem holds here unchanged: reading is
 * streaming up to LF; the size cap is checked against the raw line before any decoding; and an
 * unterminated tail at EOF is *not* a rejected frame but an incomplete read, discarded in silence.
 * What differs is what each language gets wrong for free, and that is the whole of what follows.
 *
 * **`JSON.stringify` is not a JSON encoder for untrusted trees.** It turns `NaN` and `Infinity` into
 * `null`, drops `undefined` and symbol-keyed properties from objects, turns `undefined` into `null`
 * inside arrays, and calls `toJSON` on anything that has one -- so a `Date` becomes a string and a
 * defect becomes a silently different message on the wire. Python's `json.dumps` fails the same
 * contract in its own way (it *emits* the bare tokens `NaN`/`Infinity`), which is why both sides
 * check the tree with an explicit walk -- {@link jsonTreeDefect} here, `errors.json_tree_defect`
 * there -- before encoding rather than trusting the encoder to complain. Both sides then serialize
 * *what the walk read* rather than the caller's object a second time ({@link jsonTreeSnapshot}
 * here, `framing._plain_containers` there), because nothing obliges two reads of one object to
 * agree. What differs is how easily they disagree: here an ordinary-looking object literal can do
 * it through a getter, an inherited `toJSON` or a Proxy trap, where Python needs a `dict`/`list`
 * subclass that overrides `items()`/`__iter__`.
 *
 * **A JSON number is not a JavaScript number.** `JSON.parse` reads every number into a double, so a
 * frame carrying `9007199254740993` -- which the Python server emits digit for digit -- comes back
 * here as `9007199254740992`. No protocol-defined field is a number, but a service result's `data`
 * is the workspace's own tree and can hold one. Nothing in this file can repair that on the decode
 * side; `docs/assessor-workbench-protocol.md` section 1.2 states it, names where it is reachable,
 * and names what `xavet/2` owes it.
 *
 * **`JSON.parse` cannot tell the two rejection reasons apart.** It refuses `NaN` and `Infinity` with
 * the same `SyntaxError` it raises for a trailing comma, where Python's `parse_constant` hook names
 * the constant exactly. Reporting both as `malformed-json` would leave the two implementations
 * classifying the same fixture differently while both suites stayed green -- which is precisely the
 * disagreement the shared corpus exists to expose -- so a bare `NaN`/`Infinity` token outside a
 * string is looked for explicitly before the failure is classified.
 *
 * **Reading is push-based here, pull-based there.** Python's server owns its stdin and reads it in a
 * loop; a Node client is handed chunks by a stream it does not drive. {@link FrameReader} therefore
 * takes bytes and returns the outcomes they completed, with {@link FrameReader.end} standing in for
 * the Python generator's return. The *state machine* is identical -- accumulate, cut at LF, cap
 * before decode, discard to the next LF while oversized -- and the fixtures prove it.
 */

/** The canonical frame terminator (framing rule 2), as a byte. */
export const LINE_TERMINATOR = 0x0a;

/** The CR a tolerant reader accepts immediately before the terminator. A writer never emits one. */
export const CARRIAGE_RETURN = 0x0d;

/** UTF-8 encoding of U+FEFF. A leading BOM is an invalid frame (framing rule 7). */
export const UTF8_BOM: readonly number[] = [0xef, 0xbb, 0xbf];

/**
 * The frame-size cap of framing rule 10, applied to the raw line **excluding** its terminating LF.
 * A line of exactly this many bytes is accepted; one byte more is `frame-too-large`.
 */
export const MAX_FRAME_BYTES = 16 * 1024 * 1024;

/** The two transport error codes framing can produce, spelled as `protocol-error.schema.json`
 * enumerates them. */
export const FRAME_INVALID = "frame-invalid";
export const FRAME_TOO_LARGE = "frame-too-large";

/**
 * The specific reasons a frame is refused -- finer-grained than the two wire codes on purpose.
 *
 * The code is what the peer is told; the reason is what the fixtures are *named* after
 * (`fixtures/framing/reject/<reason>--<variant>.bin`), which is what holds both implementations to
 * one classification rather than merely to "something failed". The spellings are identical to the
 * Python module's constants, byte for byte, because a shared corpus that both sides read through
 * different names is not shared.
 */
export const REASON_EMPTY_LINE = "empty-line";
export const REASON_BYTE_ORDER_MARK = "byte-order-mark";
export const REASON_INVALID_UTF8 = "invalid-utf8";
export const REASON_MALFORMED_JSON = "malformed-json";
export const REASON_NOT_AN_OBJECT = "not-an-object";
export const REASON_NON_FINITE_NUMBER = "non-finite-number";
export const REASON_FRAME_TOO_LARGE = "frame-too-large";

/** Encode-side only, and therefore never seen on the wire: the payload this client was asked to
 * send is not a plain JSON tree. */
export const REASON_NOT_A_JSON_TREE = "not-a-json-tree";

/**
 * Which wire code each reason is reported under -- the classification itself, not a convenience.
 *
 * Every reason maps to `frame-invalid` except the size cap, which has its own code because a peer
 * can act on it (send less) where the others only tell it its serializer is broken. A reason absent
 * from this table has no wire code, and the code set is closed within a major version.
 */
export const WIRE_CODES_BY_REASON: Readonly<Record<string, string>> = Object.freeze({
  [REASON_EMPTY_LINE]: FRAME_INVALID,
  [REASON_BYTE_ORDER_MARK]: FRAME_INVALID,
  [REASON_INVALID_UTF8]: FRAME_INVALID,
  [REASON_MALFORMED_JSON]: FRAME_INVALID,
  [REASON_NOT_AN_OBJECT]: FRAME_INVALID,
  [REASON_NON_FINITE_NUMBER]: FRAME_INVALID,
  [REASON_NOT_A_JSON_TREE]: FRAME_INVALID,
  [REASON_FRAME_TOO_LARGE]: FRAME_TOO_LARGE,
});

/** What a strict JSON reader accepts -- and nothing else. */
export type JsonValue = null | boolean | number | string | JsonValue[] | JsonObject;

/** A frame is one JSON *object*; never an array, never a scalar (framing rule 7). */
export interface JsonObject {
  [key: string]: JsonValue;
}

/**
 * A frame that is not a frame, classified.
 *
 * `code` is what goes on the wire; `reason` is the specific defect and `detail` the human-readable
 * explanation. `detail` never embeds the offending bytes -- a frame is untrusted input of unbounded
 * size, and echoing it back would put arbitrary content into a diagnostic that ends up in logs.
 */
export class FrameError extends Error {
  readonly code: string;
  readonly reason: string;
  readonly detail: string;

  constructor(reason: string, detail: string) {
    // A reason absent from the table is a programming error in *this* module, not a bad frame: fail
    // immediately rather than inventing an unenumerated code for it.
    const code = WIRE_CODES_BY_REASON[reason];
    if (code === undefined) {
      throw new Error(`no wire code for the frame reason ${JSON.stringify(reason)}`);
    }
    super(`${code} (${reason}): ${detail}`);
    this.name = "FrameError";
    this.code = code;
    this.reason = reason;
    this.detail = detail;
  }
}

/**
 * One decoded frame, or one refusal -- exactly one of `payload`/`error`, never both and never
 * neither.
 *
 * A union rather than two optional fields: the shape mirrors the response envelope's exactly-one-of
 * `result`/`error`, and it makes "no frame" unrepresentable rather than merely discouraged. A reader
 * that must keep serving after a bad frame cannot report it by throwing, so refusals are values.
 */
export type FrameOutcome =
  | { readonly payload: JsonObject; readonly error: null }
  | { readonly payload: null; readonly error: FrameError };

function decoded(payload: JsonObject): FrameOutcome {
  return { payload, error: null };
}

function refused(reason: string, detail: string): FrameOutcome {
  return { payload: null, error: new FrameError(reason, detail) };
}

/** How a value is named in a diagnostic: the JSON-shaped name where there is one, the constructor's
 * otherwise, so `$.at is a Date` reads the way the defect actually is. */
function describeType(value: unknown): string {
  if (value === null) {
    return "null";
  }
  if (Array.isArray(value)) {
    return "array";
  }
  if (typeof value === "object") {
    const name: unknown = (value as { constructor?: { name?: unknown } }).constructor?.name;
    return typeof name === "string" && name.length > 0 ? name : "object";
  }
  return typeof value;
}

/**
 * Whether `value` is an object literal -- not an array, and not an instance of anything. A class
 * instance encodes as its fields and reads back as a different thing entirely.
 *
 * Exported because `client.ts` asks the same question of every frame the server sends, and a second
 * spelling of "is this a JSON object?" is a second answer waiting to disagree with this one on the
 * day it matters.
 */
export function isPlainObject(value: unknown): value is JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const prototype: unknown = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

/**
 * The index of the first unpaired surrogate code unit in `text`, or `-1`.
 *
 * Pairing rather than a range test, because JavaScript spells an astral character as *two*
 * surrogate code units: `"\u{1f600}"` is a perfectly encodable code point, and a check that refused
 * every code unit in the surrogate range would refuse an emoji -- on this side of the wire only,
 * which is the class of cross-language disagreement the shared fixture corpus exists to prevent.
 */
export function loneSurrogateIndex(text: string): number {
  for (let index = 0; index < text.length; index += 1) {
    const code = text.charCodeAt(index);
    if (code < 0xd800 || code > 0xdfff) {
      continue;
    }
    if (code >= 0xdc00) {
      // A trailing surrogate with nothing in front of it.
      return index;
    }
    const next = index + 1 < text.length ? text.charCodeAt(index + 1) : 0;
    if (next < 0xdc00 || next > 0xdfff) {
      return index;
    }
    index += 1; // A well-formed pair: skip its second half.
  }
  return -1;
}

/** The offending code point named, never reproduced: this text is the peer's and ends up in a log. */
function surrogateDefect(where: string, text: string, index: number): string {
  const code = text.charCodeAt(index).toString(16).toUpperCase().padStart(4, "0");
  return (
    `${where} holds U+${code} at position ${index}, an unpaired surrogate with no UTF-8 ` +
    "encoding; JSON.stringify escapes it into a frame the peer decodes back into a string it " +
    "cannot encode, so the request would be refused rather than answered"
  );
}

/**
 * Every `[index, value]` pair `JSON.stringify` would serialize for `array`, each read exactly once.
 *
 * `SerializeJSONArray` reads the length once and then reads the indices `0 .. length - 1` with an
 * ordinary `Get` -- **through whatever accessor answers**, own or inherited, enumerable or not.
 * That property set is not `Object.keys` (own enumerable only) and it is not
 * `Object.getOwnPropertyNames` either: an index answered by a getter on the prototype belongs to it
 * and appears in neither.
 *
 * Written out here rather than delegated to `array.entries()` for a second reason: `entries` is a
 * method looked up *on the caller's array*, so an array carrying its own `entries` could hand this
 * walk a different child list than the serializer sees -- the very substitution the walk exists to
 * rule out.
 */
function* indexedEntries(array: readonly unknown[]): Generator<readonly [number, unknown]> {
  const length = array.length;
  for (let index = 0; index < length; index += 1) {
    yield [index, (array as Record<number, unknown>)[index]] as const;
  }
}

/**
 * Everything between the walk and the bytes, captured **before any payload code can run**.
 *
 * {@link jsonTreeSnapshot} guarantees that the bytes {@link encodeFrame} emits are a serialization
 * of exactly the values the walk validated. That guarantee reaches through five globals, and a
 * payload gets to run code -- a getter, a Proxy trap -- *during* the walk, so a payload could
 * otherwise replace one of them mid-flight and have arbitrary bytes emitted in place of the
 * snapshot: `JSON.stringify` produces the text, `Buffer.from`/`Buffer.concat` produce the line, and
 * `Object.create`/`Object.setPrototypeOf` are what give each copied container a **null prototype**,
 * without which a polluted `Object.prototype.toJSON` hijacks the copy exactly as it hijacks the
 * original. Reading them once at module load is the whole defence, and it costs nothing.
 *
 * The line is drawn exactly there, not around every global this file touches. `Object.entries`,
 * `Array.isArray` and `Object.getOwnPropertySymbols` are read *by the walk*, so substituting one
 * changes what is validated **and** what is emitted, in step -- the payload decides what the walk
 * sees, which it does anyway by being the payload, and never puts something else on the wire.
 * `JSON.parse` is not captured for the mirror-image reason: nothing on the decode path runs
 * payload-supplied code before it, because a frame arrives as bytes.
 *
 * None of this is a claim to defend against hostile JavaScript *executing in this process*: an
 * attacker who can install a getter in a payload can also patch this module. It is the ordinary
 * discipline that keeps a stated invariant true by construction rather than by timing.
 */
const serializeJson = JSON.stringify;
const createObject = Object.create;
const setPrototype = Object.setPrototypeOf;
const bufferFrom = Buffer.from;
const bufferConcat = Buffer.concat;

/**
 * The outcome of one walk: the first defect, or the tree to serialize. Exactly one of the two, told
 * apart by `defect` -- `value` is a `JsonValue` and `null` is a legal one, so it cannot be the
 * discriminant.
 */
type TreeSnapshot =
  | { readonly defect: string; readonly value: null }
  | { readonly defect: null; readonly value: JsonValue };

/**
 * Validate `root` **and build the tree that will be serialized**, reading every value exactly once.
 *
 * This is the whole answer to a question three earlier rounds each answered one mechanism at a
 * time: *does what the preflight walks equal what `JSON.stringify` will serialize?* Checking the
 * caller's object and then handing that same object to `JSON.stringify` makes the two reads
 * independent, and every way they can disagree is then a case to enumerate and miss:
 *
 * - **`toJSON`.** `JSON.stringify` consults it on every value it reaches -- own or inherited,
 *   enumerable or not -- and serializes what it returns. A `toJSON` installed with
 *   `Object.defineProperty`, or inherited from a polluted `Object.prototype`, is invisible to every
 *   own-enumerable walk there is.
 * - **Accessors.** The walk invokes a getter and the serializer invokes it again; nothing obliges
 *   the two reads to agree. On an *array* the getter need not even be an own enumerable property --
 *   indices are read through the prototype chain like any other.
 * - **Proxies.** A trap can answer differently on each read, and lie about its descriptors as
 *   readily as about its values, so no amount of descriptor inspection settles it.
 *
 * So the value read is *kept*: each container becomes a fresh copy holding exactly the values this
 * walk validated, and {@link encodeFrame} serializes **the copy**. The equality is then structural
 * rather than argued -- the value validated *is* the value serialized, because it is the same value
 * -- and it holds for mechanisms nobody has thought of yet, Proxies included. What a hostile object
 * can still do is decide what this walk *sees*; what it cannot do is put something else on the wire.
 *
 * The copies carry a **null prototype** for the same reason: `Object.prototype.toJSON` pollution
 * would otherwise hijack the serialization of the snapshot exactly as it hijacks the original's,
 * and a copy that inherits nothing inherits no hook. Nothing else can reach into them -- their own
 * properties are plain data, and a callable `toJSON` among the walked values is refused before it
 * gets there, being a function and so not a JSON value at all.
 *
 * The property set walked is the serializer's own: own enumerable string keys for an object
 * (`Object.entries`, which is `EnumerableOwnPropertyNames`), the indices `0 .. length - 1` for an
 * array ({@link indexedEntries}). A `toJSON` that is merely *named* like the hook -- `{"toJSON":
 * "plain data"}` -- is ordinary data and stays ordinary data, which is what Python's `json.dumps`
 * does with it and therefore what this side must do too.
 *
 * The walk is iterative and tracks the containers open on the *current* path, so neither a tree
 * nested past the engine's stack limit nor a cycle turns this check into the crash it exists to
 * prevent -- and a shared but acyclic subtree is not mistaken for a cycle. Children are pulled one
 * at a time, so a wide container whose first value is already invalid costs nothing for its
 * siblings.
 */
function jsonTreeSnapshot(root: unknown): TreeSnapshot {
  interface Frame {
    readonly path: string;
    /** The caller's container, held only to close its entry in `open` when the frame is popped. */
    readonly node: unknown;
    /** The copy being filled -- what will actually be serialized. */
    readonly copy: JsonObject | JsonValue[];
    readonly children: Iterator<readonly [string | number, unknown]>;
  }

  type Classified =
    | { readonly defect: string }
    // `frame` is non-null exactly for a container, whose children are still to be walked.
    | { readonly defect: null; readonly copy: JsonValue; readonly frame: Frame | null };

  const open = new Map<unknown, string>();

  /** Classify one value, reading it no further than once, and open a copy for it if it is a
   * container. */
  const classify = (path: string, node: unknown): Classified => {
    if (node === null || typeof node === "boolean") {
      return { defect: null, copy: node, frame: null };
    }
    if (typeof node === "string") {
      const at = loneSurrogateIndex(node);
      return at >= 0
        ? { defect: surrogateDefect(path, node, at) }
        : { defect: null, copy: node, frame: null };
    }
    if (typeof node === "number") {
      if (Number.isFinite(node)) {
        return { defect: null, copy: node, frame: null };
      }
      return {
        defect:
          `${path} is the non-finite number ${String(node)}, which JSON has no literal for; ` +
          "JSON.stringify would write null in its place, so what a consumer reads back is not " +
          "what was sent",
      };
    }

    if (Array.isArray(node)) {
      const seen = open.get(node);
      if (seen !== undefined) {
        return { defect: `${path} is a circular reference back to ${seen}` };
      }
      // Prototype dropped up front: index assignment is an own-property write and needs no
      // `Array.prototype`, and an array that inherits nothing inherits no `toJSON` either.
      const copy = setPrototype([] as JsonValue[], null) as JsonValue[];
      return {
        defect: null,
        copy,
        frame: { path, node, copy, children: indexedEntries(node) },
      };
    }

    if (isPlainObject(node)) {
      const seen = open.get(node);
      if (seen !== undefined) {
        return { defect: `${path} is a circular reference back to ${seen}` };
      }
      const symbol = Object.getOwnPropertySymbols(node)[0];
      if (symbol !== undefined) {
        return {
          defect:
            `${path} has the symbol-keyed property ${String(symbol)}; JSON object keys are ` +
            "strings, and JSON.stringify would drop it silently, so what a consumer reads back " +
            "is not what was sent",
        };
      }
      const copy = createObject(null) as JsonObject;
      return {
        defect: null,
        copy,
        frame: { path, node, copy, children: Object.entries(node)[Symbol.iterator]() },
      };
    }

    return { defect: `${path} is a ${describeType(node)}, which JSON cannot represent` };
  };

  const first = classify("$", root);
  if (first.defect !== null) {
    return { defect: first.defect, value: null };
  }

  const pending: Frame[] = [];
  if (first.frame !== null) {
    open.set(root, "$");
    pending.push(first.frame);
  }

  while (pending.length > 0) {
    const frame = pending[pending.length - 1];
    if (frame === undefined) {
      break;
    }

    const step = frame.children.next();
    if (step.done === true) {
      pending.pop();
      open.delete(frame.node);
      continue;
    }

    const [label, item] = step.value;
    const path = typeof label === "string" ? `${frame.path}.${label}` : `${frame.path}[${label}]`;
    if (typeof label === "string") {
      const at = loneSurrogateIndex(label);
      if (at >= 0) {
        return { defect: surrogateDefect(`a key of ${frame.path}`, label, at), value: null };
      }
    }

    const child = classify(path, item);
    if (child.defect !== null) {
      return { defect: child.defect, value: null };
    }

    if (typeof label === "string") {
      (frame.copy as JsonObject)[label] = child.copy;
    } else {
      (frame.copy as JsonValue[])[label] = child.copy;
    }

    if (child.frame !== null) {
      open.set(item, path);
      pending.push(child.frame);
    }
  }

  return { defect: null, value: first.copy };
}

/**
 * Describe the first way `value` is not a plain JSON tree, or `null` when it is one.
 *
 * "Plain JSON tree" means what a *strict* JSON reader accepts: objects keyed by strings, arrays,
 * strings, booleans, `null` and **finite** numbers. Nothing else -- and in particular nothing that
 * `JSON.stringify` accepts only by quietly rewriting it. This is the counterpart of
 * `errors.json_tree_defect` on the Python side, and it exists for the same reason: "does it
 * serialize?" passes on exactly the payloads that need catching.
 *
 * A string -- value or key -- holding an **unpaired surrogate** is a defect for a related reason,
 * and it is the one case this check carries where the Python side catches it in the encoder
 * instead. The two runtimes fail in opposite directions and neither one loudly: `"\udcff"` is a
 * legal JSON escape that both readers decode, and Python's `json.dumps` leaves it in the text so
 * that `str.encode("utf-8")` raises, while ES2019's well-formed `JSON.stringify` re-escapes it --
 * so the bytes this encoder would emit are *valid UTF-8* and the frame goes out looking fine. What
 * it carries is a string the peer decodes and then cannot encode: the reference server refuses such
 * a request (§4.1's "usable id") or answers `internal-error`, never the answer that was asked for.
 * A payload holding one is therefore not a frame worth sending in either language, and refusing it
 * here keeps this client from emitting what the reference server must refuse.
 *
 * The judgement is the walk of {@link jsonTreeSnapshot}, whose copy this caller discards: asking
 * only "is it a tree?" is the question the Python side's `json_tree_defect` answers, and keeping the
 * two functions the same question keeps the two implementations comparable.
 */
export function jsonTreeDefect(value: unknown): string | null {
  return jsonTreeSnapshot(value).defect;
}

/**
 * Serialize `payload` as one frame: compact UTF-8 JSON plus a single trailing LF.
 *
 * `JSON.stringify` without a replacer or indent is already compact and already leaves non-ASCII
 * unescaped, which is what makes its bytes identical to Python's
 * `json.dumps(..., separators=(",", ":"), ensure_ascii=False)` **for every payload the v1 contract
 * can carry**. The qualifier is exact: the two languages spell *numbers* differently -- Python
 * writes `1.0`, `1e+16` and `-0.0` where this side writes `1`, `10000000000000000` and `0`, and an
 * integer past 2^53 does not survive here at all. No *protocol-defined* field is a number: the
 * envelope, the error object, the handshake result and a service result's `ok`/`issues` are
 * strings, booleans, objects and arrays of those, no committed fixture holds a number outside a
 * `data` payload, and this client only ever encodes string params. Byte identity for the committed
 * fixtures is a property of this contract's payloads rather than of the two serializers; a `data`
 * tree can hold a number neither serializer would spell the same way, which is section 1.2's
 * subject and this module header's.
 *
 * Key order is the caller's, not sorted: the contract's envelope reads `protocol`, `id`, `method`,
 * `params`, and re-ordering it would make every committed fixture's bytes unreproducible.
 *
 * Throws a {@link FrameError} -- before producing a byte -- for a payload that is not a JSON object,
 * not a plain JSON tree, or one this writer's serializer refuses. The encode side throws where the
 * decode side returns outcomes, and the asymmetry is the contract's: a frame this client cannot
 * serialize is this client's defect, with no peer to answer, and it is caught before anything
 * reaches the stream. *Everything* this function refuses is a `FrameError`, the serializer's own
 * throws included -- the same invariant `encode_frame` holds on the Python side, and what lets a
 * caller catch one type.
 *
 * The size cap of framing rule 10 is enforced here too, and for the same reason the Python encoder
 * enforces it: the rule is symmetric even though the document states it from the reader's side, so a
 * frame emitted above the cap is one the peer is obliged to discard -- and a request nobody can
 * answer is worse than a request refused locally.
 */
export function encodeFrame(payload: JsonObject): Buffer {
  if (!isPlainObject(payload)) {
    throw new FrameError(
      REASON_NOT_AN_OBJECT,
      `a frame is a JSON object, not ${describeType(payload)}`,
    );
  }

  const snapshot = jsonTreeSnapshot(payload);
  if (snapshot.defect !== null) {
    throw new FrameError(REASON_NOT_A_JSON_TREE, snapshot.defect);
  }

  // The *snapshot*, not `payload`: the bytes that go out are then a serialization of exactly the
  // values the walk validated, rather than of a second reading of the caller's object that a
  // getter, an inherited `toJSON` or a Proxy trap is free to answer differently. See
  // {@link jsonTreeSnapshot}. Key order survives the copy -- both the copy and `JSON.stringify`
  // visit own properties in the same order -- so every committed fixture still reproduces byte for
  // byte. The serializer and the buffer constructors are the module-load captures, because the walk
  // above ran the payload's own code and a global replaced during it would otherwise decide these
  // bytes.
  //
  // Wrapped for the same reason `encode_frame` wraps `json.dumps`: "everything this function
  // refuses is a `FrameError`" is the contract stated above, and the serializer has a way past the
  // walk. Serializing a JSON tree is a *recursive* algorithm -- the specification's
  // `SerializeJSONProperty` calls itself per level -- while {@link jsonTreeSnapshot} is iterative,
  // so a payload nested deeper than the stack allows walks clean and then blows the stack here,
  // throwing a `RangeError` that a caller catching `FrameError` does not catch. V8 has a fast path
  // that avoids the recursion for some trees -- an ordinary `{}` chain 300,000 levels deep
  // stringifies without complaint, which is enough to hide this from a reading -- but it is
  // declined for a container with a **null prototype**, and every container of the snapshot is one,
  // so this call always meets the recursing algorithm. The depth at which it gives out is an engine
  // limit and no more stable than CPython's -- a few thousand levels here against the 512
  // that the Python encoder allows -- and the number is not the point: past it, both encoders now refuse
  // under one reason and one exception type, instead of one refusing and the other throwing
  // something nobody catches. The catch is not narrowed to `RangeError`, because the invariant is
  // about what escapes rather than about which throws were foreseen -- the snapshot is plain data
  // with a null prototype, so nothing else is *expected* to reach here at all.
  let text: string;
  try {
    text = serializeJson(snapshot.value);
  } catch (cause: unknown) {
    // The depth case is reported without quoting the throw, exactly as the Python encoder reports
    // its `RecursionError`: the message names an engine limit, and the caller's business is that
    // the frame was refused, not how deep this encoder can go. Anything else quotes what was
    // thrown, as the Python encoder's `TypeError`/`ValueError` arm does.
    const detail =
      cause instanceof RangeError
        ? "a frame is a JSON tree this writer can serialize; this payload nests deeper than the " +
          "encoder can reach the bottom of"
        : "a frame is a plain JSON tree; this writer's encoder refused it: " +
          (cause instanceof Error ? cause.message : String(cause));
    throw new FrameError(REASON_NOT_A_JSON_TREE, detail);
  }

  const line = bufferFrom(text, "utf8");
  if (line.length > MAX_FRAME_BYTES) {
    throw new FrameError(
      REASON_FRAME_TOO_LARGE,
      `a frame is at most ${MAX_FRAME_BYTES} bytes; this one encodes to ${line.length}`,
    );
  }

  return bufferConcat([line, bufferFrom([LINE_TERMINATOR])], line.length + 1);
}

/**
 * Whether a parser would actually *reach* the token at `index` -- with everything before it
 * well-formed -- rather than fail somewhere earlier.
 *
 * Python's scanner stops at the first defect it meets, so `{"a":,"b":NaN}` is a malformed frame and
 * never a non-finite one: the parser gives up at the empty value and never sees the `NaN`. Asking
 * `JSON.parse` settles that question exactly, without this file growing a second JSON parser: the
 * text up to the token, with a `null` in the token's place and the containers still open closed
 * behind it, parses if and only if the prefix was sound.
 *
 * A probe is only ever issued at a value position, so the `null` and the closers always meet the
 * prefix on a structural boundary and the junction itself can never be the syntax error. A failure
 * therefore names a defect *strictly inside* the prefix -- which every longer prefix still contains.
 * That is what lets {@link nonFiniteToken} stop at the first failure instead of re-parsing an ever
 * longer prefix once per candidate: the caller's scan is O(n) with at most one parse, rather than
 * O(n^2) with one parse per token. Framing rule 10 accepts a line of 16 MiB, and a line of 16 MiB
 * full of `,NaN` would otherwise take this single-threaded reader tens of minutes to classify.
 */
function reachesValueAt(text: string, index: number, open: readonly string[]): boolean {
  const closers = open
    .map((opener) => (opener === "{" ? "}" : "]"))
    .reverse()
    .join("");
  try {
    JSON.parse(`${text.slice(0, index)}null${closers}`);
    return true;
  } catch {
    return false;
  }
}

/**
 * The bare `NaN`/`Infinity`/`-Infinity` token `text` offers a parser as a **value**, or `null`.
 *
 * Python's `json.loads` names the constant through its `parse_constant` hook; `JSON.parse` refuses
 * it with the same `SyntaxError` it raises for a stray comma. Without this scan the two
 * implementations would classify `fixtures/framing/reject/non-finite-number--nan.bin` differently
 * while both suites stayed green.
 *
 * Which is also why the scan is not merely "the token appears somewhere outside a string". Python
 * reports the constant only where its scanner would consume one -- at a value position, reached by a
 * parse that had not already failed -- so `{NaN}`, `{"a":-NaN}` and `{"a":,"b":NaN}` are all
 * `malformed-json` there. A scan that answered `non-finite-number` for those would put the two
 * implementations on different sides of the classification the whole reason vocabulary exists to
 * hold them to, on inputs no fixture covers.
 *
 * A value position is: the start of the text, just after `:`, just after `[`, or just after a `,`
 * inside an array -- a `,` inside an object introduces the next *key*, which is why the open
 * containers are tracked. String tracking keeps `{"note":"NaN"}` -- a perfectly valid frame -- out
 * of the answer entirely. The scan only ever runs on text `JSON.parse` has already refused.
 */
function nonFiniteToken(text: string): string | null {
  let inString = false;
  /** The containers open at the current character, innermost last. */
  const open: string[] = [];
  /** The last non-whitespace character seen outside a string; empty at the start of the text. */
  let previous = "";

  for (let index = 0; index < text.length; index += 1) {
    const character = text[index] ?? "";
    if (inString) {
      if (character === "\\") {
        index += 1;
      } else if (character === '"') {
        inString = false;
        previous = '"';
      }
      continue;
    }
    if (character === '"') {
      inString = true;
      continue;
    }
    if (character === " " || character === "\t" || character === "\r" || character === "\n") {
      continue; // Whitespace never separates a value from what introduced it.
    }
    if (character === "{" || character === "[") {
      open.push(character);
      previous = character;
      continue;
    }
    if (character === "}" || character === "]") {
      open.pop();
      previous = character;
      continue;
    }

    let token: string | null = null;
    if (character === "N" && text.startsWith("NaN", index)) {
      token = "NaN";
    } else if (character === "I" && text.startsWith("Infinity", index)) {
      token = "Infinity";
    } else if (character === "-" && text.startsWith("-Infinity", index)) {
      token = "-Infinity";
    }

    const atValue =
      previous === "" ||
      previous === ":" ||
      previous === "[" ||
      (previous === "," && open[open.length - 1] === "[");

    if (token !== null && atValue) {
      if (reachesValueAt(text, index, open)) {
        return token;
      }
      // The prefix is already broken, and a prefix that fails here fails for every later candidate
      // (see `reachesValueAt`). Continuing would re-parse a longer prefix per token -- quadratic
      // work on a line the cap says may reach 16 MiB.
      return null;
    }
    previous = character;
  }
  return null;
}

/** `fatal: true`, so invalid UTF-8 is an error rather than a string full of U+FFFD -- which would
 * turn framing rule 8's "invalid UTF-8 is an invalid frame" into "invalid UTF-8 is mangled data". */
const STRICT_UTF8 = new TextDecoder("utf-8", { fatal: true });

/**
 * Classify one complete raw line -- everything between two LFs, the terminator excluded.
 *
 * The order of the checks is the order of the contract's own list, and it is deliberate: each check
 * names a defect the *next* one would report less usefully. A BOM would otherwise surface as
 * "unexpected token", invalid UTF-8 as replacement characters inside an apparently fine frame, and a
 * `NaN` as an ordinary syntax error.
 */
function decodeLine(raw: Uint8Array): FrameOutcome {
  // Framing rule 2: exactly one CR immediately before the LF is tolerated. A second is content, and
  // content is the JSON parser's business.
  const line =
    raw.length > 0 && raw[raw.length - 1] === CARRIAGE_RETURN ? raw.subarray(0, raw.length - 1) : raw;

  if (line.length === 0) {
    return refused(REASON_EMPTY_LINE, "a frame is a JSON object; this line has no bytes");
  }

  if (UTF8_BOM.every((byte, index) => line[index] === byte)) {
    return refused(
      REASON_BYTE_ORDER_MARK,
      "a frame must not begin with a byte-order mark; the encoding is UTF-8 by contract",
    );
  }

  let text: string;
  try {
    text = STRICT_UTF8.decode(line);
  } catch (cause: unknown) {
    return refused(
      REASON_INVALID_UTF8,
      `a frame must be valid UTF-8: ${cause instanceof Error ? cause.message : String(cause)}`,
    );
  }

  let payload: unknown;
  try {
    payload = JSON.parse(text);
  } catch (cause: unknown) {
    const token = nonFiniteToken(text);
    if (token !== null) {
      return refused(
        REASON_NON_FINITE_NUMBER,
        `${token} is not a JSON number and is forbidden in both directions`,
      );
    }
    return refused(
      REASON_MALFORMED_JSON,
      `a frame must be one JSON value: ${cause instanceof Error ? cause.message : String(cause)}`,
    );
  }

  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    // `null`, `true`, a number, a string and an array all land here. A falsy test would miss the
    // array and the non-empty string.
    return refused(REASON_NOT_AN_OBJECT, `a frame is a JSON object, not ${describeType(payload)}`);
  }

  return decoded(payload as JsonObject);
}

function tooLarge(size: number): FrameOutcome {
  return refused(
    REASON_FRAME_TOO_LARGE,
    `a frame is at most ${MAX_FRAME_BYTES} bytes; this line reached ${size}`,
  );
}

/** Where {@link FrameReader} reports the one event that is neither a frame nor an error. */
export type FrameLog = (message: string) => void;

export interface FrameReaderOptions {
  /**
   * Receives the discard notice of framing rule 9: bytes accumulated at EOF with no terminating LF.
   * Defaults to `process.stderr`, because stdout carries frames and nothing else (rule 4).
   */
  readonly log?: FrameLog;
}

/**
 * The reading half of the codec: bytes in, {@link FrameOutcome}s out.
 *
 * Push-based because a Node client is handed chunks rather than driving a stream, but the state
 * machine is exactly the Python generator's. Never throws for anything the peer can do: a bad line
 * comes back as a refusal and reading continues with the next one, which is what "the server
 * answers, resynchronizes, and keeps serving" means in `docs/assessor-workbench-protocol.md`
 * section 6.
 *
 * Completed lines are cut with `indexOf` on each incoming chunk and the pieces are joined only when
 * a terminator is actually found, so a frame spread over a thousand reads is concatenated once
 * rather than a thousand times.
 */
export class FrameReader {
  private readonly log: FrameLog;
  /** The pieces of the line currently being accumulated, joined only at its terminator. */
  private parts: Uint8Array[] = [];
  private pending = 0;
  /**
   * True between "this line has already exceeded the cap" and the LF that ends it. While set, every
   * byte is dropped on arrival: the line has been answered, and buffering the rest of it would be
   * the memory exhaustion the cap exists to prevent.
   */
  private discarding = false;

  constructor(options: FrameReaderOptions = {}) {
    this.log = options.log ?? ((message: string): void => void process.stderr.write(message));
  }

  /**
   * Feed one chunk; return every outcome it completed, in order.
   *
   * **The chunk is borrowed, not copied.** A line that ends inside `chunk` is cut from it and
   * decoded before this call returns, but the tail of an *unterminated* line is retained as a view
   * into `chunk` until the LF arrives in a later call. Node's `stream.on("data")` hands out a fresh
   * buffer each time, which is what this reader is written for; a caller that fills one reusable
   * buffer over and over must pass a copy, or a frame split across two reads is reassembled from
   * bytes that have since been overwritten. (The Python reader copies into a `bytearray` instead,
   * because a `read()` loop there is the caller's own buffer by convention.)
   */
  push(chunk: Uint8Array): FrameOutcome[] {
    const outcomes: FrameOutcome[] = [];
    let offset = 0;

    while (offset < chunk.length) {
      const index = chunk.indexOf(LINE_TERMINATOR, offset);

      if (index < 0) {
        const rest = chunk.subarray(offset);
        if (this.discarding) {
          return outcomes;
        }
        this.parts.push(rest);
        this.pending += rest.length;
        if (this.pending > MAX_FRAME_BYTES) {
          outcomes.push(tooLarge(this.pending));
          this.startDiscarding();
        }
        return outcomes;
      }

      const segment = chunk.subarray(offset, index);
      offset = index + 1;

      if (this.discarding) {
        // The LF that ends the oversized line: it was answered when the cap was crossed, so
        // resynchronization is complete and nothing is emitted for the remainder.
        this.discarding = false;
        continue;
      }

      const size = this.pending + segment.length;
      const line = this.parts.length === 0 ? segment : Buffer.concat([...this.parts, segment], size);
      this.parts = [];
      this.pending = 0;

      outcomes.push(size > MAX_FRAME_BYTES ? tooLarge(size) : decodeLine(line));
    }

    return outcomes;
  }

  /**
   * End of input. Reports what was discarded, and emits **nothing**.
   *
   * Framing rule 9: until an LF arrives the reader has no message at all, so an unterminated tail is
   * an incomplete read rather than a rejected frame. Answering it would demand both a specific error
   * *and* no response for the same bytes -- which is why `fixtures/framing/eof-tail/` is its own
   * category in both languages.
   */
  end(): void {
    if (this.discarding) {
      this.log("discarded the unterminated tail of an oversized frame at end of input\n");
    } else if (this.pending > 0) {
      this.log(
        `discarded ${this.pending} byte(s) at end of input: ` +
          "an unterminated frame is an incomplete read, not a rejected frame\n",
      );
    }
    this.parts = [];
    this.pending = 0;
    this.discarding = false;
  }

  private startDiscarding(): void {
    this.discarding = true;
    this.parts = [];
    this.pending = 0;
  }
}

/**
 * Read every chunk of `chunks` to end of input and return the outcomes, in order.
 *
 * The convenience the tests and the fixture corpus are written against; a live client drives
 * {@link FrameReader} directly from a stream's `data` and `end` events.
 */
export function readFrames(
  chunks: Iterable<Uint8Array>,
  options: FrameReaderOptions = {},
): FrameOutcome[] {
  const reader = new FrameReader(options);
  const outcomes: FrameOutcome[] = [];
  for (const chunk of chunks) {
    outcomes.push(...reader.push(chunk));
  }
  reader.end();
  return outcomes;
}
