# Assessor Workbench — the `xavet` stdio protocol

**Status: v1 frozen.**

This document is normative. It is the wire contract between the XAVET assessor-workbench application
services and any client that is not the `xavet` command line. It was frozen at the end of M2Db-1,
and not earlier: only
after an independent headless TypeScript client had driven a real Python server process end to end.
A contract frozen without a second implementation is a contract that is merely self-consistent; this
one is not.

**The freeze takes effect when M2Db-1 merges**, not at the commit that first wrote "v1 frozen" on
this line. That commit declared the contract; thirteen rounds of review then followed, which between them
corrected places where this document described the implementations wrongly or stayed silent where
they had already settled something. The mechanical test (rule 5 below)
shows that none of those corrections moved
accepted wire behaviour. After the merge, rule 1 is absolute.

### The freeze rule

1. **Nothing accepted in v1 changes.** The framing contract (§1), the envelope and the error model
   (§2, §4), the handshake and its capability list (§3, §6), and each of the six accepted method
   contracts are immutable. An incompatible change to any of them mints **`xavet/2`** — a new
   `protocol` token, a new `$id` namespace suffix, and a new document. It never edits this one.
2. **The committed schemas and every conformance fixture are byte-stable.**
   `tools/assessment/tests/test_m2db1_acceptance.py` pins the SHA-256 of each file under
   `tools/assessment/workbench/protocol/schemas/` and `.../fixtures/`, so an edit to a frozen
   artifact fails the suite instead of shipping quietly. Changing a pinned digest *is* changing the
   contract, and is reviewed as such.
3. **Adding a method stays additive**, under the six rules of §5: new schema files, new fixture
   files, one new registry row, and no edit to any existing schema — the envelope included. The
   seven mutating methods of §3.1 arrive that way in M2Dc, still under `xavet/1`.
4. **The freeze covers the contract, not its implementations.** Either side may be rewritten freely
   so long as the three artifacts below still agree; that freedom is what freezing the contract
   buys.
5. **Pre-merge review corrections to this document are in scope; nothing after the merge is.** A
   frozen document may still be *wrong* — describing behaviour the implementations do not have, or
   staying silent where they had already settled something. Correcting that is not rule 1's
   business, because rule 1 protects what is *accepted on the wire*, and prose that never matched
   the code was never accepted by anything. The test is mechanical and is applied per correction:
   no pinned digest moves, no fixture is added or edited, no reason or error
   code enters the vocabulary, and no input that v1 answered starts being refused. A correction
   failing that test is a `xavet/2` change and gets one.

**Companion to:** `docs/assessor-workbench-cli.md` (the same services behind the other front end).

**Code:** `tools/assessment/workbench/protocol/` — the schemas, the conformance fixtures and the
server; `clients/vscode/src/protocol/` — the headless TypeScript client.

The protocol adds **no assessment logic and no new application service**. Every method is a
one-to-one call onto a function that already shipped in M2Da, exactly as the CLI verbs are. Where
this document and `docs/assessor-workbench-cli.md` §4.2 describe the same service, they describe the
same answer: the protocol carries the service's `Result` JSON verbatim.

**The frozen contract is three things together**, not one. A JSON Schema fixes message *shape*; it
says nothing about event ordering, shutdown, id reuse, resynchronization after a bad frame, or stdout
purity. What is frozen is:

1. this document;
2. `tools/assessment/workbench/protocol/schemas/` plus the conformance fixtures under
   `tools/assessment/workbench/protocol/fixtures/`;
3. the lifecycle and conformance tests in `tools/assessment/tests/test_protocol_*.py`,
   `tools/assessment/tests/test_m2db1_acceptance.py` and `clients/vscode/src/test/`.

---

## 1. Framing (normative)

The transport is **NDJSON over stdin/stdout**: one UTF-8 JSON object per line, LF-terminated.

```text
<UTF-8 JSON object><LF>
<UTF-8 JSON object><LF>
```

There are no `Content-Length` headers. There are no binary messages; newlines inside JSON strings are
escaped by JSON itself; and a line-oriented format is materially simpler to implement and test
*identically* in two languages, which is the property this milestone is buying. The cost — a hard
prohibition on raw newlines and absolute stdout purity — is enforced by tests rather than hoped for.

The eleven points below are the whole framing contract.

1. One **request** or one **response** is exactly one JSON object on one line. v1 defines **no
   notifications**: every frame from the client expects exactly one response frame.
2. The canonical terminator is the single byte `LF` (`0x0A`). A reader **may** tolerate a preceding
   `CR` for robustness; a writer **never** emits one.
3. JSON is serialized **compactly** — no pretty-printing, no literal newlines inside the frame.
4. `stdout` carries protocol frames and nothing else. All logging, diagnostics and tracebacks go to
   `stderr`.
5. The server **flushes** after every frame.
6. Reading is **streaming up to LF**: one `read()` is not one message, and one message may span many
   reads.
7. Empty lines, a byte-order mark, JSON arrays and JSON scalars are **invalid frames**.
8. `NaN` and `Infinity` are forbidden in both directions. Invalid UTF-8 is an invalid frame. The
   prohibition is on the **literal tokens**: `NaN`, `Infinity` and `-Infinity` are not JSON, and a
   frame containing one is refused. A syntactically valid number that *overflows* the reader's float
   type — `1e999` — is a conformant JSON number that both reference implementations accept and read
   back as an infinity, and neither refuses it. A writer must not emit one; a reader is not required
   to detect one, and no conformance fixture covers the case. Because a frame **is** UTF-8, every
   string it carries must have a UTF-8 encoding: `"\udcff"` is a legal JSON escape that both
   reference implementations decode without complaint, but the unpaired surrogate it denotes cannot
   be encoded back out, so a **writer refuses** a payload holding one rather than emitting a line it
   would itself have to refuse. A reader accepts such a frame, and the server then answers a request
   whose `id` is unusable for that reason with `request-invalid` (§4.1) — the one field it would
   otherwise be obliged to echo. A reader may also refuse a frame nested **deeper than its own
   parser goes** (RFC 8259 §9 allows the limit explicitly); it refuses it as an ordinary framing
   violation — `frame-invalid`, then resynchronize — and never by ending the session. The limit is
   the reader's, not the contract's, and the two reference implementations differ on where it falls:
   the Python one states a limit of 512 levels, V8's parser is iterative and has no
   practical one, so a reader without a limit simply judges such a frame like any other. No v1
   message nests beyond a handful of levels, no conformance fixture covers the case, and nothing a
   client does depends on which side the line falls. What is *not* optional is the shape of the
   refusal: an error frame and a session that keeps serving, never a process that dies over a line
   the size cap told the peer to expect an answer to.
9. `EOF` on stdin ends the connection. **Bytes accumulated but not terminated by LF at EOF are
   discarded**; no response is emitted for them, and the fact is logged to stderr.
10. A frame-size limit of **16 MiB** is enforced against the raw line **before** JSON decoding, so a
    hostile or runaway frame is rejected without ever being parsed. On exceeding it the server emits
    `frame-too-large` and **resynchronizes by discarding bytes up to and including the next LF**.
    The limit is **symmetric**: a writer never emits a line above it either. A frame the peer is
    obliged to discard is a frame that answers nothing, so an over-large response is refused by its
    own encoder and the request is answered with `internal-error` instead.
11. `stdout` has exactly one writer, which serializes frames. In v1 the server is sequential, so this
    is a single-ownership invariant rather than a concurrency mechanism; it is stated in the contract
    so that a future concurrent server needs no contract change.

### 1.1 An unterminated tail is not a rejected frame

Point 9 and point 7 are about different things, and conflating them produces a fixture set that
contradicts its own invariants. Bytes with no trailing LF are an **incomplete read**: until an LF
arrives the reader has no message at all, and if EOF arrives first the bytes are dropped with nothing
emitted. A rejected frame, by contrast, is a complete line that is not a valid frame, and it produces
a specific error. Filing the two together would demand both a specific error *and* no response for
the same input. They get separate fixture categories in both languages — see §7.

### 1.2 A number is carried exactly and read back approximately

This is the third documented asymmetry, after §3.2's and §2's, and it is the only one that is
*between the two reference implementations* rather than between two documents. It is stated here for
the same reason as the others: an unwritten gap is a trap.

**The wire is exact; the readers are not equally exact.** A JSON number has no size or precision
limit (RFC 8259 §6 says so, and warns about exactly this). The Python server holds integers of
unbounded width and emits them digit for digit; the TypeScript client's `JSON.parse` reads every
number into an IEEE-754 double. So the server can emit `9007199254740993` — verified, byte for byte
— and the client reads back `9007199254740992`, with no error on either side. The same holds for a
decimal carrying more significant digits than a double keeps. Both implementations are conformant:
RFC 8259 §6 permits a reader its own range and precision, and neither is obliged to detect the loss.

**No protocol-defined field is affected; `data` is.** Every field this contract *declares* — the
envelope, the error object, the handshake result, and the `ok`/`issues` half of a service result —
is a string, a boolean, an object or an array of those, and no committed fixture carries a number
outside a `data` payload. `data` is the service's own tree carried verbatim — the shared service
result schema leaves it unconstrained on purpose (§2.1) — and workspace content is untrusted,
so any JSON number a workspace holds can reach a client. Two paths are reachable today,
and both were verified by running them rather than argued:

- `workspace.show` → `last_operation.detail`, whose subschema is deliberately open, so a YAML
  integer of any width in `workspace.yaml` reaches the wire;
- `plan.show` → `artifacts.reference_input_payload.content.entries[].nodes[]`, which is
  SUT-extracted content the reference-input schema types as *any* JSON value.

**A client that needs a number in `data` exactly cannot get it from `JSON.parse`.** The reference
client does not try: it reads `data` with `JSON.parse` like any frame and neither detects nor
repairs a rounded number, because detection would mean a second JSON parser on every frame and
repair would mean handing callers a value the type `JsonValue` cannot express. A client comparing a
number in `data` against a value it holds elsewhere — a size, an identifier, a counter — must
therefore either compare it as text (which the frame carries exactly) or parse the frame with a
big-number-aware reader of its own.

**Stated rather than repaired, and the reason is the freeze plus the direction of the defect.**
Constraining `data` — a numeric range, or numbers-as-strings — would edit a frozen schema and move
a pinned digest (freeze rules 1 and 2) in order to refuse content the workspace legitimately holds
and v1 already answers, which is the one direction freeze rule 5 forbids. Nor could an encoder-side
rule help: the loss happens on **decode**, in the peer, after bytes that were already correct. So
the behaviour is pinned by a test on each side — the server's exact digits, the client's rounded
read — and `xavet/2` is where a numeric `data` field either gets a stated range or is spelled as a
string.

---

## 2. Message shapes

```json
{"protocol":"xavet/1","id":"1","method":"session.initialize","params":{"client":"headless","client_version":"0.1.0"}}
{"protocol":"xavet/1","id":"1","result":{"server_version":"0.1.0","protocol_version":"1.0","methods":["workspace.show","workspace.validate","intake.show","scope.show","plan.show"]}}
{"protocol":"xavet/1","id":"2","method":"scope.show","params":{"root":"/abs/workspace"}}
{"protocol":"xavet/1","id":"2","result":{"ok":true,"data":{"profile_id":"...","scope":{}},"issues":[]}}
{"protocol":"xavet/1","id":"3","error":{"code":"method-unknown","message":"no such method: plan.freeze"}}
{"protocol":"xavet/1","id":null,"error":{"code":"frame-invalid","message":"frame is not a JSON object"}}
```

- `protocol` is `"xavet/1"` on **every** frame in both directions.
- `id` is a client-chosen string, echoed verbatim.
- **`id` is `null` when the server could not determine one** — a malformed frame, invalid UTF-8, an
  empty line, an oversized frame, or an envelope whose `id` is missing or not a string. `id` is
  therefore typed `["string","null"]` in the response envelope, and a client must tolerate an
  uncorrelated error frame rather than treating it as a fatal parse failure.
- Exactly one of `result` / `error` is present in a response.
- For a service method, `result` **is** the `Result` JSON verbatim: `ok`, `data`, `issues`.

**The response envelope does not repeat the request envelope's `minLength: 1` on `id`, and an empty
response `id` is uncorrelated.** This is the second documented asymmetry after §3.2's, and it is
stated here for the same reason: a gap is only a trap while it is unwritten. A request `id` is a
non-empty string (`protocol-envelope-request.schema.json`); a response `id` is typed
`["string","null"]` and nothing more, so `{"id":""}` is *schema-valid*. It is also unsendable and
unusable at both ends:

- **No conformant server emits it.** `session.usable_id` calls an `id` usable only when it is a
  non-empty, UTF-8-encodable string, and everything else becomes `None` — which serializes as
  `null`, never `""`. A *request* carrying `{"id":""}` is refused by the request envelope at §4.2
  step 3, and that refusal is itself answered with `id: null`.
- **No conformant client can act on it.** A client that had chosen `""` for a request would have
  sent a frame the request envelope rejects, so there is never an outstanding request to match. A
  client therefore treats an empty response `id` exactly as it treats `null`: **uncorrelated** —
  surfaced out of band, never fatal (§6.1), and never matched against a request. The reference
  client's `usableId` applies one rule to both ends of the wire, deliberately.

The asymmetry is **stated rather than repaired**. Adding `minLength: 1` to the response envelope
would move a pinned digest (freeze rule 2) and edit a frozen schema (rule 1) in order to refuse a
frame nothing produces — the cost is certain and the benefit is zero. So the behaviour is pinned by
a test on each side, so it cannot be rediscovered as a surprise, and `xavet/2` is where the response
envelope gains the `minLength` the request envelope already has.

### 2.1 The schemas

| Schema | Governs |
| --- | --- |
| `protocol-envelope-request.schema.json` | the common request frame shape, and nothing method-specific |
| `protocol-envelope-response.schema.json` | the common response frame shape; exactly one of `result`/`error` |
| `protocol-error.schema.json` | the transport error object and its closed code set |
| `protocol-handshake-result.schema.json` | `session.initialize`'s result, including the capability list |
| `protocol-service-result.schema.json` | the shared `ok`/`data`/`issues` shape the five read-only methods return |
| `method-<name>-params.schema.json` | one per method, reached only through the dispatcher's registry |
| `method-<name>-result.schema.json` | one per method, likewise |

Every `$id` is `tag:tarandevich.org,2026:xavet:protocol:<filename stem>:v1` — deliberately **not**
`...:xavet:assessment:...`. That namespace is for assessment documents: it is auto-registered in the
offline schema registry, its members enter frozen assessment bundles and participate in their hashes,
and it is governed by the repo rule forbidding JSON Schema `enum` outside `catalog/vocabulary.yaml`.
Handshake states and transport error codes are exactly the closed sets that rule was never meant to
cover. Method names are **not** such a set — see §5 — so the freedom this namespace grants is spent
on the error model and nowhere else.

---

## 3. The method surface (v1.0)

| Method | Service | Params | Writes |
| --- | --- | --- | --- |
| `session.initialize` | — | `client`, `client_version` | no |
| `workspace.show` | `workspace.open_workspace` | `root` | no |
| `workspace.validate` | `workspace.validate_workspace` | `root` | **never** |
| `intake.show` | `intake_service.get_profile_view` | `root` | no |
| `scope.show` | `scope_service.get_scope_view` | `root` | no |
| `plan.show` | `plan_service.get_plan_review_view` | `root` | **no** |

`root` is the workspace root as an absolute filesystem path. It maps one-to-one onto every service
function's `root` argument and onto the CLI's `-w/--workspace`. The server resolves nothing on the
client's behalf and never defaults it to a working directory: a long-lived service process has no
meaningful one.

### 3.1 Eleven workspace CLI verbs are thirteen protocol operations; the other twenty-four have no method

`plan review` is overloaded in the CLI — without `--actor`/`--confirm` it is a read-only view
(`get_plan_review_view`), with them it is a state transition (`review_plan`). At the protocol level,
where a method name must be unambiguous, that is two operations. The full v1 surface is therefore
**5 read-only + 7 mutating + `session.initialize`**.

"Eleven" counts the **workspace** verbs, which is every verb this protocol is about. The other
twenty-four CLI verbs — the three `arxml` verbs and the twenty-one `session` verbs — are each
accounted for below, and this section is where this repository records which CLI verb has no
protocol method and why.

`arxml validate` (M3B-1a, CLI §4.4) is the twelfth CLI verb and has no protocol method **by
design**: it drives no application service and touches no workspace at all — it reads a document and
a schema the operator names through trusted configuration and writes a record where they say — so
there is nothing for a method to dispatch onto and nothing a session would hold. A protocol method for it would also have
to carry the schema declaration over the wire, which is exactly the trust boundary it is
kept away from.

`arxml read` (M3B-1b, CLI §4.5) is the thirteenth CLI verb and has none for the first of those
reasons: it too drives no application service and touches no workspace, reading one document named
on the command line into a normalized graph and writing nothing at all. The second reason does not
apply — a read declares no schema — but the first is sufficient, and the document it is given comes
from the operator rather than from a workspace precisely so that the assessed party cannot choose
which artifact is read.

`arxml compare` (M3B-2a, CLI §4.6) is the fourteenth CLI verb and has none for the same first
reason, and for a sharper form of the second: it is pointed at *five* documents — the candidate, the
contract, the identity map, the schema-validation record and the per-test policy — and three of them
can arrive from the party being assessed. Carrying that lot over the wire is the trust boundary
a protocol is kept away from, and there is no workspace state for a session to hold
on either side of it.

All three verbs remain CLI-only in v1; none is a `method-unknown` placeholder awaiting M2Dc, because
none has a service to dispatch onto in any version.

**The twenty-one `session` verbs of M3A-1, M3A-2a and M3A-2b (CLI §4.2) have no method either, and for
a different reason than those three.** `session init`, `add-participant`, `declare`, `open`, `show`,
`validate` and `repair` are M3A-1's seven; `trial-start`, `trial-action`, `trial-close`,
`evidence-add` and `evidence-show` are the five M3A-2a added for what an open session records; and
`input-checkpoint-start`, `input-fact`, `input-checkpoint-close`, `checkpoint`, `evidence-resolve`,
`gate-record`, `checkpoint-show`, `close` and `correct-participant` are the nine M3A-2b added for
what any of it means for the assessment. Each drives exactly one application service: in
`workbench/session_service.py` (`init`, `open`), `workbench/participant_service.py`,
`workbench/declaration_service.py`, `workbench/session_view_service.py` (`show`, `validate`),
`workbench/session_close_service.py` or `workbench/session_repair_service.py` for the session itself,
and in `workbench/trial_service.py`, `workbench/evidence_service.py`,
`workbench/input_checkpoint_service.py`, `workbench/checkpoint_service.py`,
`workbench/resolution_service.py`, `workbench/gate_service.py` or
`workbench/checkpoint_view_service.py` (`checkpoint-show`) for what it records. They are separate
modules because each holds one job, and the import direction between them is downward and acyclic.
Each is shaped so a `session.*` method could dispatch onto exactly one of them, which is what all
three parts of M3A owed this protocol, and all of it. What stops the methods from being added is not
their shape but the freeze rule above: v1.0 is frozen, growth under `xavet/1` is additive, and
the CLI is the release-bearing interface for the milestones on the path to Release 0.1,
so the session's protocol surface is M3D's work, after the release. Until then those names are
answered like any other name v1.0 does not carry, with `method-unknown`. They are counted apart from
the eleven for the reason the count exists at all: the eleven are the verbs that operate on a
*workspace*, and an assessment session is a second root, with a manifest, a lifecycle and issue codes
of its own.

M3C's three `session` verbs — `compare`, `verdicts` and `report` (CLI §4.2), which bring the group
to twenty-four — have no method for the same reason. They drive `workbench/comparison_service.py` and
`workbench/report_service.py`; `report` drives one of two functions, so a protocol would carry its
publication as a method of its own.

**One name is already taken, and the two senses are unrelated.** `session.initialize` is *this
protocol's* session: one client's conversation with one `xavet-service` process, opened by the
handshake of §6 and gone when the process pair is. M3A-1's assessment session is a directory on disk
governed by its own manifest, which outlives every process that ever touches it — nothing about the
two is the same notion but the English word. The collision is recorded in
`workbench/assessment_session.py`'s module docstring, and is why that module is named for its schema
rather than for its concept: `workbench/protocol/session.py` already holds the other sense, one
import away. It is written here as well because the consequence is the protocol's own: a future
`session.*` surface for the assessment session would sit under the same prefix as
`session.initialize`, meaning two things, so M3D has to name it deliberately rather than inherit it.

The read-only plan view is named **`plan.show`**, not `plan.review`, precisely so that it cannot
collide with the future `plan.review.confirm` — and it reads symmetrically with `workspace.show`,
`intake.show` and `scope.show`. `plan.review` is itself `method-unknown` in v1, so the rename cannot
silently half-land.

The seven mutating methods are **M2Dc**, and all arrive additively under `xavet/1`:

```text
workspace.init
workspace.repair
intake.import-profile
intake.import-reference
plan.build
plan.review.confirm
plan.freeze
```

None of them is reachable in v1.0. Each is answered with `method-unknown`.

### 3.2 The two front ends resolve paths differently, on purpose

This is the one documented input-handling difference between the CLI and the protocol, and it is
stated here rather than left to be discovered:

- `xavet` resolves `-w/--workspace` with `Path.resolve()` (`workbench/cli/main.py`). A command line
  runs *in* a working directory, so a relative path and a symlinked one both have an obvious
  intended meaning, and resolving them is the courtesy a shell user expects.
- The protocol resolves **nothing**. It takes `root` exactly as the client wrote it. A server with
  no meaningful working directory cannot resolve a relative path honestly, and a server that
  silently rewrote an absolute one would answer about a workspace the client never named — through
  a symlink, say, whose two ends the client may well be distinguishing deliberately.

A client wanting the CLI's behaviour resolves the path itself before sending it. Anything comparing
the two front ends' answers must hand both the *same already-resolved* input; `clients/vscode/src/
test/e2e/service.e2e.test.ts` does exactly that, because on macOS the system temporary directory is
itself a symlink and an unresolved root makes the two descriptors disagree about a link rather than
about this contract.

**"Absolute" is a client obligation, not a server-enforced constraint.** `root`'s schema requires a
non-empty string and nothing further — no `pattern`, no `format`, no absoluteness keyword — and the
dispatcher adds no check of its own. A **relative** `root` is therefore *answered*, not refused: it
reaches the service as written, the filesystem resolves it against the **server process's** working
directory, and the answer echoes it back unchanged. That directory is whatever launched
`xavet-service` — in M2Db-2, the editor's — so a relative root names a workspace the client cannot
predict and cannot verify from the answer. Send an absolute path.

v1 leaves it that way deliberately. Narrowing the schema would move a frozen digest, and refusing an
input v1 already answers is the one direction the freeze rule forbids; a `params-invalid` here would
also break any client that happens to share the server's working directory today. So the constraint
is stated here, pinned by a test that asserts it is **unenforced** (so the gap cannot be
rediscovered as a surprise), and left to the client until a major version can narrow it.

---

## 4. Response classes

The CLI already decided how each kind of failure is reported. The protocol reuses that decision
rather than inventing a second, contradictory one.

| What happened | How it is reported | CLI analogue |
| --- | --- | --- |
| a service `Result` with `ok: true` | a **successful** response frame carrying `ok`/`data`/`issues` verbatim | exit 0 |
| a service `Result` with `ok: false` | a **successful** response frame carrying that failed result verbatim | exit 1 |
| a raised `WorkbenchError` | converted with **`as_result()`** into exactly that same failed `Result`, in a **successful** response frame | exit 1 |
| a framing violation, malformed request, unknown method, invalid params, or unexpected exception | an `error` frame | exit 2 / 3 |

**A `WorkbenchError` is never an `internal-error`.** `workbench/cli/main.py` already treats that
exception as a *reportable failure*, not a crash — it returns `exc.as_result()`. A protocol that
called it `internal-error` would be a second opinion about the same event, and would hide an ordinary
refusal behind a transport fault.

Consequently, a client must **not** treat `ok: false` as a failure of the call. It is a legitimate
answer about the assessment.

### 4.1 Error codes (v1.0)

| Code | Cause | `id` |
| --- | --- | --- |
| `frame-invalid` | not a JSON object, BOM, empty line, scalar, array, `NaN`/`Infinity`, invalid UTF-8, malformed JSON | `null` |
| `frame-too-large` | raw line exceeds 16 MiB; resynchronize to the next LF | `null` |
| `request-invalid` | a JSON object that is not a valid request envelope — missing/non-string `method`, missing/non-string/unencodable `id`, missing `protocol` | echoed if a usable string `id` is present, else `null` |
| `protocol-version-unsupported` | `protocol` is not `xavet/1` | echoed if a usable string `id` is present, else `null` |
| `handshake-required` | a service method arrived before `session.initialize` | echoed |
| `handshake-duplicate` | a second `session.initialize` on one session | echoed |
| `id-duplicate` | `id` already used in this session | echoed |
| `method-unknown` | no such method | echoed |
| `params-invalid` | params fail the method's params schema | echoed |
| `internal-error` | an unexpected exception that is **not** a `WorkbenchError`; message sanitized, traceback to stderr | echoed, or `null` when the id is what cannot be written |

The code set is closed within a major version: a new transport fault class is a new major version.

A **usable** `id` is a non-empty JSON string that a frame can carry. Absent, `null`, non-string and
empty-string ids are all unusable and are answered with `id: null`: echoing one would invite a client
to correlate a response against a request it never sent. So is a string with no UTF-8 encoding — an
unpaired surrogate, which arrives through a legal JSON escape and could not be echoed by any frame
(§1 point 8); a request carrying one is refused with `request-invalid` and `id: null`.

`internal-error` echoes its id like every other correlated code, with one last-resort exception: an
`id` the server cannot write — one whose length or encoding makes *every* answer unwritable — is
dropped and the fault is reported uncorrelated. That is the alternative to a session that dies over
the id a peer chose, and §6.1 already obliges a client to tolerate an uncorrelated frame.

### 4.2 The table lists codes; this is their precedence

Where one frame is wrong in more than one way, the answer is decided in this order:

1. **framing** — `frame-too-large` (measured against the raw line, before any decoding), then
   `frame-invalid`. A line that never became a JSON object has no envelope to be judged against;
2. **`protocol`** — its *absence* is `request-invalid` (there is no version to be unsupported), its
   presence with any value but `xavet/1` is `protocol-version-unsupported`;
3. **the rest of the request envelope** — `request-invalid`, including an `id` that is a non-empty
   string but has no UTF-8 encoding, since no answer could echo it;
4. **handshake state** — `handshake-required` / `handshake-duplicate`;
5. **the id registry** — `id-duplicate`;
6. **the method** — `method-unknown`;
7. **its params** — `params-invalid`.

`internal-error` is not a step in that order; it is what remains when no step above it applied.

Two consequences are contract-visible, and neither is an accident of implementation:

- **The version gate runs before the envelope is validated**, even though the table above lists
  `request-invalid` first. A peer speaking another major version must be told *that*, not handed a
  critique of an envelope it never promised to write. The table is ordered for reading, not for
  precedence — which is what §4.2 exists to say.
- **A frame refused before step 5 consumes nothing.** Its `id` is not registered, so a client
  answered `handshake-required` may initialize and re-send the identical frame; and a client that
  re-sends its handshake verbatim is told `handshake-duplicate` — the thing it actually did —
  rather than `id-duplicate`. **A frame that reached step 5 has already spent its `id`**, whatever
  it is answered with: `method-unknown` and `params-invalid` are decided at steps 6 and 7, and are
  therefore answered *under* an id the session now considers used. A client correcting such a
  request must retry it under a **new** id; re-sending it under the same one is `id-duplicate`.
  This is the order the registry has to run in for `id-duplicate` to mean what §6 says it means —
  "reused anywhere in the session" — since a request that was answered has been answered whether the
  answer was a result or a refusal.

---

## 5. Extensibility model

After the freeze, an accepted v1 message shape is immutable, and an incompatible change to the
envelope, the error model, or any one of the six accepted method contracts of §3 — the five
read-only methods and `session.initialize` — mints **`xavet/2`**.

**Adding a method is not an incompatible change** — provided all six rules below hold. Each is an
acceptance test in `tools/assessment/tests/test_protocol_contract.py`,
`tools/assessment/tests/test_m2db1_acceptance.py` or
`clients/vscode/src/test/unit/acceptance.test.ts`, because every one is easy to violate accidentally
while writing the *first* five methods.

1. The base envelope schema validates **only the common frame shape** — `protocol`, `id`, `method`,
   `params` as an object. It does not constrain `method` with an `enum`, and it does **not** `$ref`,
   `oneOf` or `if`/`then` over the methods that exist today. (Error codes may remain an `enum`: that
   set really is closed within a major version.)
2. Every method has its **own** params schema and its **own** result schema, held in a **method
   registry** in `dispatch.py` — `name -> (params_schema, service_callable, result_schema)`. The
   dispatcher selects the schema after reading `method`; the envelope never points at it.
3. `session.initialize`'s `methods` is an **extensible capability list**. Its schema constrains
   element shape, never list membership.
4. An **old client ignores unknown capabilities** it receives.
5. A **new client checks for a capability before calling it**, rather than assuming a server version
   implies a method. `server_version` is informational and must never be used for this.
6. Adding a method creates **new** schema and fixture files and modifies **none** of the existing
   ones — including the envelope.

Rules 1 and 2 are what make rule 6 achievable: any `oneOf` in the envelope naming the five current
methods would have to be edited for the sixth.

Rules 1, 2, 3 and 6 are properties of the *schemas and registry* and are checked in Python
(`test_m2db1_acceptance.py`). Rules 4 and 5 are properties of the *client* and are checked in
TypeScript (`acceptance.test.ts`) — a Python test cannot prove TypeScript client behavior without
running Node, and pretending otherwise would fake an acceptance claim across a language boundary.

---

## 6. Session lifecycle

The server is **sequential in v1**. It reads a frame, dispatches it, writes the response, then reads
the next. This is a deliberate simplification for a read-only surface and a single client: no
executor, no worker lifecycle, no in-flight registry, no shutdown drain. An unused executor would be
untested machinery in the middle of a frozen contract.

Two consequences are part of the contract:

- `id-duplicate` means **an id reused anywhere in the session**, not an in-flight collision.
- Clients must not assume responses can arrive out of order in v1 — though a correct client
  correlates by `id` regardless, which is what makes a future concurrent server an implementation
  change rather than a contract change.

The session proceeds:

1. The client sends `session.initialize`. Any service method before it is `handshake-required`; a
   second one is `handshake-duplicate`.
2. The client reads the capability list from the handshake result and calls only methods it names.
3. A malformed or oversized frame is answered and the reader **resynchronizes past the next LF**. It
   does not end the session.
4. `EOF` on stdin ends the session. The process exits 0 after a clean EOF, and non-zero otherwise —
   the full set of codes is §6.2.
5. `SIGTERM` terminates the process without emitting a partial frame.

### 6.1 What a client does with a frame it cannot speak

§4.1 says what the *server* does with a request whose `protocol` is not `xavet/1`. The mirror
obligation is the client's, and v1 states it here rather than leaving each implementation to settle
it privately:

- A **response** frame whose `protocol` is not exactly `xavet/1` — including one carrying no
  `protocol` at all — **fails the session**. The client rejects every outstanding request with an
  incompatible-protocol error and attempts **no** further method call: not one further byte is
  written. Reading a frame from another major version as though it were this one is the single
  mistake after which nothing else in the session can be trusted.
- The handshake result's `protocol_version` is **not** a second gate. Its minor component moves when
  methods are added additively (§5), so gating on it would turn every compatible extension into a
  breaking change. The frame's `protocol` token is the only version gate there is.
- An error `code` the client does not recognize is **carried through** to the caller, never
  swallowed and never rewritten. The code set is closed within a major version, so an unknown code
  diagnoses a defective peer — and hiding it would hide the one fact that identifies it.
- An `id: null` error frame is uncorrelated, not fatal: the client surfaces it out of band and keeps
  serving the requests still in flight (§2). An `id: ""` frame is treated identically, and §2 says
  why the response envelope permits one at all.
- **A client validates what it acts on, and ignores what it does not.** The response, error and
  handshake-result schemas are closed (`unevaluatedProperties: false`), so a *server* that adds a
  property to any of them has left `xavet/1` — rule 6 of §5 forbids editing an existing schema, so
  additivity within this major version happens through new method schemas and the capability list,
  never through a wider envelope. A *client* is nevertheless **not obliged to enforce that**, and
  the reference client does not: it checks every member it reads, exhaustively and by the committed
  schema's own rule, and it neither rejects nor reports a member it has no use for. The line is not
  laxness, it is where enforcement changes an answer: a repeated capability makes `supports()` speak
  for a method the server never advertised, so it is refused; an unrecognized error `code` is the
  one fact identifying a defective peer, so it is carried through; an unknown property changes
  nothing the client would do, so failing the caller's request over it would discard a readable
  answer to buy a diagnostic nobody asked for. Re-deriving the closed schemas at runtime would also
  mean keeping a second copy of them in `client.ts`, which is the same second registry the third
  bullet refuses. **The conformance authority is the schema corpus and its fixtures (§7), not the
  client**; a server that emits an unknown property fails those, and that is where it should fail.
- A **handshake answer the client cannot read** — a `result` that is not the shape §2 requires,
  including a `methods` list that repeats an entry, or a frame that is neither a readable result nor
  a readable refusal — **fails the session**, exactly as a timed-out handshake does. The server
  answered, so its state machine has advanced; a retry is `handshake-duplicate` and every method is
  `handshake-required`.

  Stated generally, because the deadline is one route into that state and not the only one: **once
  the `session.initialize` frame has been written, only a refusal leaves the session retryable — and
  only the first one.** An `error` frame is retryable because §4.2 decides every refusal at or before
  the step that sets the server's initialized flag, which is what keeps the `params-invalid` recovery
  open. A failure *before* the frame reaches the transport — a payload the client could not encode —
  is retryable for the plainer reason that nobody read it. Everything else after the write is fatal
  to the session: a deadline, an unreadable answer, a write the transport refused. "Not refused"
  rather than "not answered" is the test, because a client that cannot classify what came back cannot
  conclude anything from it, and the only wrong guess is the one that ends in `handshake-duplicate`.

  The retry that a refusal keeps open is **one** retry, and a client **must** bound it: a second
  refused `session.initialize` on the same connection **fails the session**. §4.2 guarantees a
  conformant server refuses a first handshake at or before the step that would advance it, so a peer
  that refuses the *corrected* handshake as well is one whose state the correction did not reach —
  including a peer that answers a first handshake `handshake-duplicate`, which §4.2 says cannot
  happen. Without the bound, that peer puts the client in exactly the state the bullet above
  forbids: every retry refused on the wire, every method refused locally, forever. The bound is a
  **count**, not a code test — the third bullet obliges a client to carry an unrecognized `code`
  through rather than judge it, and a client that decided retryability by reading codes would be
  keeping a second copy of the vocabulary of §4.1. The refusal's own code stays visible in the
  resulting fault, so nothing is swallowed.

A client **may** put a deadline on a request; the reference client does, defaulting to 30 s and
allowing it to be disabled. This is client policy and not part of the wire contract — the server
never learns of it and there is no cancellation frame in v1 (§8), so the answer to a request the
client gave up on still arrives, and arrives correlated to an id nothing is waiting for. Two
consequences follow from the rest of this document and are stated here so that no client has to
rediscover them:

- A timed-out request has still **spent its `id`** — `id-duplicate` means "reused anywhere in the
  session" (§6), and the server has no way to know a client stopped waiting. A retry is a **new**
  `id`, exactly as it is after `params-invalid`.
- That late answer is an **uncorrelated** frame by the time it lands, and the bullet above already
  says what to do with one: surface it out of band, do not fail the session over it.
- A deadline is a guard against a *hung* peer, so it must be long enough that a slow-but-correct
  answer arrives inside it. Getting that wrong turns a working call into an unretryable one for the
  caller that keyed on the original id, which is why the reference client's default is generous and
  overridable rather than tight.
- **`session.initialize` is the one request a deadline cannot leave retryable.** The server's state
  machine advances when it *reads* the handshake, not when the client reads the answer, so a client
  that gave up waiting cannot know whether the session is negotiated — and if it is, a second
  `session.initialize` is `handshake-duplicate` (§4.1) while every method is `handshake-required`.
  Both remaining moves are refused. A client must therefore treat a timed-out handshake as
  **fatal to the session** and reconnect rather than retry on the same connection; the reference
  client fails the session outright, so its later calls reject locally without sending anything. The
  handshake answer that lands afterwards is an uncorrelated frame like any other, and is not adopted
  after the caller has been told the session was lost.

### 6.2 Process invocation and exit codes

`xavet-service` takes **no arguments**: the transport is stdin/stdout and there is nothing to
configure. Any argument is a usage error, reported on stderr and exited immediately, rather than a
process silently blocking on a stdin that will never carry a frame.

| Code | Meaning |
| --- | --- |
| **0** | Clean EOF on stdin; every frame read was answered. |
| **2** | Usage: the process was invoked with arguments. Mirrors the CLI's exit 2. |
| **3** | Unrecoverable fault — stdout unavailable or already owned, an I/O failure writing a frame (a peer that closed the pipe reaches the server this way), or an exception that escaped the loop's own guards. Mirrors the CLI's exit 3. |
| **128 + signum** | `SIGINT` (130) or `SIGTERM` (143) ended the session. The shell's convention. |

`SIGINT` and `SIGTERM` are handled identically: the signal is raised at once when nothing is in
flight, and deferred to the end of the current frame otherwise, so termination never leaves a partial
line on the wire (§1, point 11). A process manager can therefore read 143 as "we stopped it" and 3 as
"it failed", which is the distinction that decides whether a restart is worth attempting.

This section records the process contract that shipped with M2Db-1; it adds nothing to the wire
contract of §1–§5 and is not a change to it.

---

## 7. Conformance fixtures

Four distinct sets, because they answer four different questions.

| Set | Location | Content | Expected outcome |
| --- | --- | --- | --- |
| schema documents | `fixtures/schema/{valid,invalid}/*.json` | one JSON document per file, no framing | validates / fails against a named schema |
| framing — accepted | `fixtures/framing/accept/*.bin` | exact well-formed bytes | decodes to a specific object |
| framing — rejected | `fixtures/framing/reject/*.bin` | BOM, invalid UTF-8, empty line, array, scalar, malformed JSON, `NaN` | **a specific error**, then resynchronize past the next LF |
| framing — EOF tail | `fixtures/framing/eof-tail/*.bin` | bytes with **no trailing LF** | **silently discarded at EOF**: no error, no response frame |
| oversized frame | *generated in the test* | a >16 MiB line | `frame-too-large`, then resynchronize; never committed |

Each invalid schema fixture is named `<schema stem>--<reason>.json` and is asserted to fail **for
that reason**, not merely to fail. A fixture that stopped exercising its intended rule and started
failing incidentally would otherwise keep the suite green while testing nothing.

Both languages load the **same** framing fixtures. That is the mechanism that makes two
implementations one contract rather than two guesses.

---

## 8. Deliberately out of scope for M2Db-1

- The seven mutating methods (M2Dc).
- Notifications, server-initiated frames, cancellation, progress and streaming results. v1 is
  strictly request/response.
- Concurrency: no in-flight registry, no out-of-order responses, no shutdown drain.
- Authentication, authorization and transport encryption. The transport is a pipe to a child process
  on the same machine; there is no network listener, and adding one would be a different contract.
- Any VS Code concept — the extension shell, Tree Views, virtual documents (M2Db-2), and Workspace
  Trust, Restricted Mode, VSIX packaging and Remote SSH discovery (M2Dc). The protocol layer is an
  editor-agnostic wire contract and its headless client imports nothing from `vscode`.
