"""The XAVET assessor-workbench stdio protocol: a versioned wire contract over the M2Da services.

M2Db-1. This package holds the *transport* and nothing else: NDJSON framing, the handshake and
session state, a declarative method registry, and the sequential server loop. It adds **no
assessment logic and no new application service** -- every method is a one-to-one call onto a
function that already shipped in M2Da, exactly as the `xavet` CLI verbs are.

Three things are worth knowing before reading anything else here:

* **The normative contract is `docs/assessor-workbench-protocol.md`**, not this code. A JSON Schema
  fixes message *shape*; it says nothing about event ordering, shutdown, id reuse, resynchronization
  after a bad frame, or stdout purity. The frozen contract is the document, the schemas plus their
  conformance fixtures, and the lifecycle tests, together.
* **The schemas under `schemas/` are an *interface* contract, never an *assessment* artifact.** They
  live under their own `tag:tarandevich.org,2026:xavet:protocol:<name>:v1` namespace, deliberately
  outside the assessment namespace: that one is auto-registered in the offline schema registry, feeds
  frozen assessment bundles and their hashes, and is governed by the repo rule forbidding JSON Schema
  `enum` outside `catalog/vocabulary.yaml`. Handshake states and transport error codes are exactly
  the closed sets that rule was never meant to cover.
* **A failed `Result` is not a protocol error.** A service returning `ok: false`, and a
  `WorkbenchError` converted with `as_result()`, are both delivered in a *successful* response frame
  carrying that failed result -- precisely as `workbench/cli/main.py` reports them. Only framing
  violations, malformed requests, unknown methods, invalid params and genuinely unexpected exceptions
  produce an `error` frame.

This module is an intentionally empty package marker: the protocol's public surface is its wire
format, and importing a convenience alias from here would create a second, Python-only way to spell
something the contract already spells once.
"""
