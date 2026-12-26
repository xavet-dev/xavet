# `tools/assessment/workbench/protocol/`

**Status: v1 frozen.** It was frozen only
after an independent headless TypeScript client had driven a real Python server process end to end.
A contract frozen without a second implementation is a contract that is merely self-consistent.

The normative document is **`docs/assessor-workbench-protocol.md`**. This directory is its
executable half.

Every file under `schemas/` and `fixtures/` is **byte-stable** from the freeze on:
`tools/assessment/tests/test_m2db1_acceptance.py` pins each one's SHA-256, so an edit to a frozen
artifact fails the suite rather than shipping quietly. Changing a pinned digest is changing the
contract — see the freeze rule at the top of the normative document. Adding a *method* is still
additive: new schema files, new fixture files, one new registry row in `dispatch.py`, and no edit to
anything already here.

## What is here

| Path | Holds |
| --- | --- |
| `schemas/protocol-*.schema.json` | the envelope, the transport error model, the handshake result, and the shared service-result shape |
| `schemas/method-*-params.schema.json` | one params schema per method, reached **only** through the dispatcher's registry |
| `schemas/method-*-result.schema.json` | one result schema per method, likewise |
| `fixtures/schema/valid/` | one well-formed document per schema |
| `fixtures/schema/invalid/` | one targeted violation per schema, each expected to fail for a *named* reason |
| `fixtures/framing/accept/` | exact well-formed bytes that decode to a specific frame — and that the encoder reproduces byte for byte |
| `fixtures/framing/reject/` | a complete line that is not a frame, named `<reason>--<variant>.bin`, followed by one well-formed frame so resynchronization is observable in the same input |
| `fixtures/framing/eof-tail/` | bytes with **no** trailing LF: silently discarded at EOF — no error, no response |
| `framing.py` | the NDJSON codec: `encode_frame`, `read_frames`, `FrameError` and the 16 MiB cap |
| `session.py` | the handshake, the version check and the session state machine: `Session`, `Call`, the response-frame builders, and six of the ten transport error codes |
| `dispatch.py` | the method registry — `name -> (params schema, service, result schema)` — and the remaining three error codes |
| `server.py` | the process: the sequential loop, stdout purity, EOF shutdown and signal handling. It defines **no** error code of its own |

The framing fixtures are `.bin`, not `.json`, because several of them are deliberately **not**
decodable — a byte-order mark, a truncated UTF-8 sequence, a `NaN` token, a missing terminator — and
a `.json` extension would invite an editor, a formatter or a future glob to "fix" exactly the
property under test. The three directories are separate because the contract distinguishes three
outcomes: a frame, a *specifically* classified refusal, and silence. The oversized-frame case has no
fixture at all: a >16 MiB file would be paid for by every clone forever to test a length comparison,
so both languages generate it in the test.

## Two rules that are easy to break by accident

**1. The envelope never names a method.** `protocol-envelope-request.schema.json` validates
`protocol`, `id`, `method` and `params` as shapes and stops there — no `enum` over `method`, no
`$ref`/`oneOf`/`if`/`then` selecting a per-method schema. Adding a method must create new files and
modify none of the existing ones; an envelope that enumerated today's methods would have to be edited
for tomorrow's, which is precisely the incompatibility the extensibility model exists to prevent.
`tools/assessment/tests/test_protocol_contract.py` proves this by validating a *hypothetical sixth
method* against the committed schemas with zero edits.

**2. These schemas are not assessment schemas.** Their `$id`s are
`tag:tarandevich.org,2026:xavet:protocol:<filename stem>:v1`. They are never registered in
`tools/assessment/resolver.py`'s offline registry, never enter a frozen assessment bundle, and never
participate in its hashes — and, correspondingly, they are declared in
`_wheel_inventory.EXPECTED_PROTOCOL_SCHEMAS`/`EXPECTED_PROTOCOL_FIXTURES`, never in the assessment
inventories those sets are asserted disjoint from. Because this namespace is outside the assessment
one, JSON Schema `enum` is permitted here; the freedom is spent on the transport error codes and
nowhere else.

## Naming

A schema's `$id` is pinned to its own filename, as on the assessment side. Method names contain dots
(`session.initialize`); filenames hyphenate them (`method-session-initialize-params.schema.json`), so
the mapping is mechanical and a schema cannot be filed under a method that does not exist.
