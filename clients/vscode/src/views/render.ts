/**
 * The presentation serializer (M2Db-2, Task 9) -- a JSON tree, rendered for a human to read.
 *
 * **This is presentation, not a formatter of record.** The authoritative bytes of every generated
 * artifact stay in the workspace and the authoritative digest stays the service's `content_hash`.
 * `plan.show` carries each artifact's `content` as a **parsed** tree --
 * `plan_service.get_plan_review_view` builds `{name: {"object", "path", "content_hash", "content"}
 * …}` and the service never held the original bytes -- so "exactly the bytes the service returned"
 * is not achievable here and is not claimed. What *is* claimed is that the text below parses back
 * to the exact tree that was handed in, and that identical trees always render identically.
 *
 * **The shape is a stated parity property, not a private choice.**
 * `render_json` in `tools/assessment/workbench/cli/_output.py` renders `xavet --format json` as
 * `json.dumps(payload, indent=2, sort_keys=True)`, and this module reproduces that call's text:
 *
 * * two-space indent, one entry per line, `{}` and `[]` for empty containers;
 * * keys sorted by **code point** -- Python's `sorted()` over `str`, which is not JavaScript's
 *   default string comparison: the latter compares UTF-16 code units, so it orders an astral key
 *   before `U+FF3A` where Python orders it after;
 * * every character outside printable ASCII escaped as `\uXXXX`, which is `json.dumps`'s
 *   `ensure_ascii=True` default -- an astral character becomes its surrogate pair, exactly as
 *   CPython emits it.
 *
 * The expected strings in `artifactDocuments.test.ts` were **measured** against CPython 3 rather
 * than reasoned about, because "what `json.dumps` does" is the kind of claim that is almost right.
 *
 * * numbers written as CPython's `repr` writes them, which is *not* `JSON.stringify`'s output:
 *   the two agree on the shortest round-tripping digits and disagree on when to use scientific
 *   notation and how to write the exponent (`1e-05` against `0.00001`, `1e-07` against `1e-7`).
 *   {@link writeNumber} holds the rule and the measured table.
 *
 * **One asymmetry is inherent and is not papered over.** A JSON `1.0` parses to the JavaScript
 * number `1` and to the Python float `1.0`, and the two re-serialize as `1` and `1.0`. The same
 * loss covers `-0.0` -> `0` and `1e16` -> `10000000000000000`: every one of them is a *float
 * literal* that `JSON.parse` has already turned into a number indistinguishable from an integer.
 * Nothing in this client can recover the distinction, because it is gone before this module sees
 * the tree. The parity claim is therefore about layout, key order, escaping and number *form* --
 * everything a reader navigates by -- and the fidelity claim is the round trip through `JSON.parse`.
 *
 * Pure, and deliberately so: no `vscode`, no filesystem, no clock, no locale. `toLocaleString` and
 * `Intl` are absent by construction, so the same tree renders the same text on every machine.
 */

/** The indent `json.dumps(indent=2)` uses, one level. */
const INDENT_STEP = "  ";

/** The escapes `json.dumps` writes as short forms rather than as `\uXXXX`. */
const SHORT_ESCAPES: Readonly<Record<string, string>> = Object.freeze({
  '"': '\\"',
  "\\": "\\\\",
  "\b": "\\b",
  "\f": "\\f",
  "\n": "\\n",
  "\r": "\\r",
  "\t": "\\t",
});

/**
 * `value` as indented, key-sorted, ASCII-only JSON text.
 *
 * Accepts anything, because the input is whatever the service sent and a serializer that threw on
 * an unexpected shape would turn a surprising artifact into no artifact at all. A value JSON has no
 * form for -- `undefined`, a function, a symbol -- renders as `null`, which is what `JSON.stringify`
 * does with the same input and is the only answer that keeps the text parseable.
 */
export function renderJson(value: unknown): string {
  return writeValue(value, "");
}

/** One value at `indent`, which is the indentation of the line it starts on. */
function writeValue(value: unknown, indent: string): string {
  if (value === null || value === undefined) {
    return "null";
  }
  if (typeof value === "string") {
    return writeString(value);
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "number") {
    // `NaN` and the infinities have no JSON form. CPython writes them as bare `NaN`/`Infinity`,
    // which is not JSON and would not parse back; `null` keeps the round-trip claim true.
    return Number.isFinite(value) ? writeNumber(value) : "null";
  }
  if (Array.isArray(value)) {
    return writeArray(value, indent);
  }
  if (typeof value === "object") {
    return writeObject(value as Record<string, unknown>, indent);
  }
  return "null";
}

/**
 * One finite number, written the way CPython writes it.
 *
 * `JSON.stringify` is *not* enough here, and the difference is measurable rather than theoretical.
 * Both languages emit the shortest digits that round-trip, but they choose positional or scientific
 * notation by different thresholds and write the exponent differently:
 *
 * | value | `json.dumps` | `JSON.stringify` |
 * | --- | --- | --- |
 * | `1e-5` | `1e-05` | `0.00001` |
 * | `1e-7` | `1e-07` | `1e-7` |
 *
 * Python's `repr(float)` goes scientific below `1e-4` and writes at least two exponent digits with
 * an explicit sign; JavaScript goes scientific only below `1e-6` and writes the exponent bare. So
 * the digits come from `toExponential()` -- which, with no argument, is specified to produce exactly
 * the shortest uniquely-identifying mantissa -- and the *layout* is chosen by Python's rule.
 *
 * Integral values keep `String`'s output, which is CPython's `int` repr for everything JSON can
 * carry, and are expanded through `BigInt` past `1e21` where JavaScript would switch to exponent
 * form and Python would not. What is *not* recoverable -- and is not attempted -- is the int/float
 * distinction itself: a JSON `1.0`, `-0.0` or `1e16` has already become an ordinary JavaScript
 * number by the time this module sees it, so it renders as `1`, `0` and `10000000000000000` where
 * CPython would write `1.0`, `-0.0` and `1e+16`. That loss happens in `JSON.parse`, before this
 * module exists, and papering over it would mean guessing which literal the service sent.
 */
function writeNumber(value: number): string {
  if (Number.isInteger(value)) {
    return Math.abs(value) < 1e21 ? String(value) : BigInt(value).toString();
  }
  const [mantissa = "", exponent = "0"] = value.toExponential().split("e");
  const power = Number(exponent);
  if (power >= -4) {
    // Python and JavaScript agree on positional form throughout this range, and a non-integral
    // double is always below 2**52, so the upper threshold Python has at 1e16 cannot be reached.
    return String(value);
  }
  const sign = power < 0 ? "-" : "+";
  return `${mantissa}e${sign}${String(Math.abs(power)).padStart(2, "0")}`;
}

/** An array: `[]` when empty, otherwise one entry per line at one more level of indent. */
function writeArray(items: readonly unknown[], indent: string): string {
  if (items.length === 0) {
    return "[]";
  }
  const inner = indent + INDENT_STEP;
  const lines = items.map((item) => inner + writeValue(item, inner));
  return `[\n${lines.join(",\n")}\n${indent}]`;
}

/** A mapping: `{}` when empty, otherwise one key per line, in code-point order. */
function writeObject(mapping: Record<string, unknown>, indent: string): string {
  const keys = Object.keys(mapping).sort(compareCodePoints);
  if (keys.length === 0) {
    return "{}";
  }
  const inner = indent + INDENT_STEP;
  const lines = keys.map(
    (key) => `${inner}${writeString(key)}: ${writeValue(mapping[key], inner)}`,
  );
  return `{\n${lines.join(",\n")}\n${indent}}`;
}

/**
 * Python's ordering of two `str`s: code point by code point.
 *
 * Not `a < b`. JavaScript compares UTF-16 code units, so `"\u{10000}"` (leading unit `0xD800`)
 * sorts before `"Ｚ"` there and after it in Python. Both keys are legal in a JSON document, and
 * a client that disagreed with the CLI about their order would disagree about the rendering of any
 * artifact that carried one.
 */
function compareCodePoints(left: string, right: string): number {
  const a = codePointsOf(left);
  const b = codePointsOf(right);
  const shared = Math.min(a.length, b.length);
  for (let index = 0; index < shared; index += 1) {
    const first = a[index] ?? 0;
    const second = b[index] ?? 0;
    if (first !== second) {
      return first < second ? -1 : 1;
    }
  }
  return a.length - b.length;
}

/** The code points of a string, astral characters counted once. */
function codePointsOf(value: string): number[] {
  return [...value].map((character) => character.codePointAt(0) ?? 0);
}

/**
 * One JSON string literal, escaped the way `json.dumps(ensure_ascii=True)` escapes one.
 *
 * Iterated by **code unit** rather than by code point, which is what produces the surrogate-pair
 * escapes CPython writes for an astral character: `😀` becomes `"\ud83d\ude00"` in both.
 */
function writeString(value: string): string {
  let out = '"';
  for (let index = 0; index < value.length; index += 1) {
    const character = value.charAt(index);
    const short = SHORT_ESCAPES[character];
    if (short !== undefined) {
      out += short;
      continue;
    }
    const code = value.charCodeAt(index);
    if (code < 0x20 || code >= 0x7f) {
      out += `\\u${code.toString(16).padStart(4, "0")}`;
      continue;
    }
    out += character;
  }
  return `${out}"`;
}
