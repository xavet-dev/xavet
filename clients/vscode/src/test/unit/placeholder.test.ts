/**
 * The runner, proven wired before there is any protocol code for it to run.
 *
 * M2Db-1's whole argument is that a contract validated by a second, independent implementation is
 * worth more than one validated by its own author. That argument is worth nothing if the second
 * implementation's test runner silently executes zero files -- which is the default failure of a
 * `spec` glob pointing at a build directory that a `pretest` step forgot to fill. These assertions
 * are deliberately about the *harness*: that TypeScript compiled, that Mocha loaded the compiled
 * output rather than the source, and that it did so from this package.
 *
 * Mocha's `failZero` (set in `package.json`) covers the complementary case -- a run that matched no
 * spec at all is a failure, not a pass.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { PACKAGE_NAME, packageRoot } from "../support/package-tree";

describe("the Node test harness", () => {
  it("runs compiled JavaScript emitted from this package's TypeScript sources", () => {
    // Compiled, not transpiled on the fly: there is no ts-node in this package's dependency list,
    // and the e2e task depends on `out/` being a real build.
    assert.equal(path.extname(__filename), ".js");
    assert.equal(
      path.relative(packageRoot(), __filename),
      path.join("out", "test", "unit", "placeholder.test.js"),
    );

    const source = path.join(packageRoot(), "src", "test", "unit", "placeholder.test.ts");
    assert.ok(fs.existsSync(source), `missing the source this test was compiled from: ${source}`);
  });

  it("resolves the package root it was launched from", () => {
    const manifest = JSON.parse(
      fs.readFileSync(path.join(packageRoot(), "package.json"), "utf8"),
    ) as { name: string; private: boolean };

    assert.equal(manifest.name, PACKAGE_NAME);
    // Never published: this package exists to be built and run from the repository.
    assert.equal(manifest.private, true);
  });

  it("runs on a Node that satisfies the declared engine range", () => {
    const major = Number(process.versions.node.split(".")[0]);
    assert.ok(Number.isInteger(major), `unparseable Node version: ${process.versions.node}`);
    assert.ok(major >= 24, `Node ${process.versions.node} is below the declared engines floor`);
  });
});
