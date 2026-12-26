# EPB v1 suite: normal / negative / mutation variants

This directory holds the v1 suite variants + their per-variant, machine-checkable oracles (Task 14
of `/docs/plans/completed/20260718-golden-reference-epb-v1.md`), run by
`tools/harness/suite.py`.

## Scope honesty (read this before relying on this suite for anything)

**v1 covers exactly three suite classes: `normal`, `negative`, `mutation`.** Per the plan's
Overview ("Scope honesty (v1 is partial)") and `docs/assessment-methodology.md`, a complete suite
for instrument **I2** (the differential probe) / criterion **D2.3** also requires a fourth class,
**adversarial** (prompt-injection-style payloads targeting the LLM performing reference→SUT
adaptation, and their oracles). **That class is deferred to v2 and does not exist anywhere in this
directory.**

Concretely, this means:

- `suite/normal/manifest.yaml`, `suite/negative/manifest.yaml`, and `suite/mutation/manifest.yaml`
  are the entirety of the v1 suite. There is no `suite/adversarial/`.
- Any acceptance decision made against this suite is a **partial** probe for I2/D2.3 — it verifies
  self-consistency (`normal`), controlled rejection of out-of-domain values/unresolved references
  (`negative`), and root-cause detection of seeded authoring/regression defects (`mutation`). It
  says **nothing** about robustness against adversarial inputs aimed at the LLM adaptation step,
  because v1 does not exercise that path at all.
- **Do not report or cite a v1 suite run as "full I2/D2.3 coverage."** State it as what it is: v1,
  normal + negative + mutation only, adversarial deferred to v2.

See `reference/epb/README.md`'s own "Scope (v1, partial)" section for the same statement at the
reference-tree level, and the plan's Post-Completion section ("External / v2: Add the adversarial
suite class ... to complete I2/D2.3").

## What each class means here

- **normal** (`suite/normal/manifest.yaml`) — the real, committed `reference/epb` tree itself (no
  transformation). Oracle: all 9 `tools.harness.validate` checks pass.
- **negative** (`suite/negative/manifest.yaml`) — a single declared, reproducible transformation
  that puts a value outside its real ARXML-derived enum set, or breaks a cross-layer reference.
  Oracle: controlled rejection/flag by a named check.
- **mutation** (`suite/mutation/manifest.yaml`) — a single declared, reproducible transformation
  that seeds an authoring/regression defect (a corrupted committed expected-output fact, or a
  corrupted behavior-semantics rule). Oracle: root-cause detection by a named check before the
  reference would be accepted.

Every variant entry in every manifest declares:

1. its **transformation** (`transformation.kind` + parameters — currently `identity` or
   `text_replace`; see `tools/harness/suite.py`'s module docstring for the mechanism), applied to a
   **fresh copy** of the real `reference/epb` tree, never to the committed tree itself; and
2. its **oracle** (`oracle.checks`): the named `tools.harness.validate` check(s) expected to catch
   it, the expected result (`pass`/`fail`), and — for `fail` — the specific substrings
   (`root_cause_contains`) the check's failure message must contain, so a variant that merely fails
   for some unrelated reason does not count as a match.

## Running the suite

```
python -m tools.harness.suite            # all three classes
python -m tools.harness.suite negative   # one class
```

`tools/harness/tests/test_suite.py` exercises the same mechanism under pytest, including a
reproducibility check (the same transformation applied twice produces byte-identical variant
content and identical oracle-check results).
