/**
 * The point at which a red Extension Host suite becomes a green run.
 *
 * `src/test/integration/index.ts`'s `run()` is the only thing `@vscode/test-electron` consults: a
 * resolved promise is reported to CI as a pass. Neither of its two refusals -- no specs found, and
 * a non-zero failure count -- had a test, so `harness.test.ts` would have passed unchanged if
 * `run()` had resolved on failures. Both decisions are `support/host-suite.ts`'s now, and this is
 * where they are pinned.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { compiledSpecs, suiteRefusal } from "../support/host-suite";
import { packageRoot } from "../support/package-tree";

describe("deciding whether the Extension Host run passed", () => {
  it("refuses a run that found no specs at all", () => {
    // A build that did not run and a path pointing at the wrong directory look identical from
    // here, and both are indistinguishable from a suite that passed.
    const refusal = suiteRefusal("/out/test/integration", [], 0);

    assert.ok(refusal instanceof Error);
    assert.match(refusal.message, /no compiled integration specs under \/out\/test\/integration/);
  });

  it("refuses a run with failures, and counts them in its own sentence", () => {
    assert.match(
      String(suiteRefusal("/out", ["a.test.js"], 1)?.message),
      /^1 Extension Host test failed$/,
    );
    assert.match(
      String(suiteRefusal("/out", ["a.test.js"], 3)?.message),
      /^3 Extension Host tests failed$/,
    );
  });

  it("accepts a run that found specs and failed none", () => {
    assert.equal(suiteRefusal("/out", ["a.test.js", "b.test.js"], 0), null);
  });

  it("prefers the empty-list refusal when both would apply", () => {
    // Order matters: "nothing ran" explains "nothing failed", and reporting the failure count of a
    // suite that never loaded would send the reader looking for a test that does not exist.
    assert.match(String(suiteRefusal("/out", [], 4)?.message), /no compiled integration specs/);
  });
});

describe("gathering the compiled Extension Host specs", () => {
  let directory = "";

  before(() => {
    directory = fs.mkdtempSync(path.join(os.tmpdir(), "xavet-host-suite-"));
    fs.mkdirSync(path.join(directory, "nested"));
    fs.writeFileSync(path.join(directory, "beta.test.js"), "");
    fs.writeFileSync(path.join(directory, "alpha.test.js"), "");
    fs.writeFileSync(path.join(directory, "index.js"), "");
    fs.writeFileSync(path.join(directory, "helper.test.js.map"), "");
    fs.writeFileSync(path.join(directory, "nested", "gamma.test.js"), "");
  });

  after(() => {
    fs.rmSync(directory, { recursive: true, force: true });
  });

  it("finds every compiled spec, recursively, in a stable order", () => {
    assert.deepEqual(
      compiledSpecs(directory).map((spec) => path.relative(directory, spec)),
      ["alpha.test.js", "beta.test.js", path.join("nested", "gamma.test.js")],
    );
  });

  it("finds the real integration specs where the build puts them", () => {
    // Non-vacuity for the driver itself: an empty answer here is exactly what the refusal above is
    // written against, and this suite runs from the same `out/` tree the host driver reads.
    const compiled = path.join(packageRoot(), "out", "test", "integration");
    if (!fs.existsSync(compiled)) {
      assert.fail(`${compiled} does not exist; the integration tier was not compiled`);
    }

    assert.ok(compiledSpecs(compiled).length > 0, `no specs under ${compiled}`);
  });
});
