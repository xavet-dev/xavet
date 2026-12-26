/**
 * The Extension Host harness, proven wired before any UI depends on it (M2Db-2, Task 1).
 *
 * `src/test/unit/placeholder.test.ts` makes exactly this argument for the plain-Node tier, and for
 * the same reason: a suite whose runner silently executes zero files is indistinguishable from a
 * suite that passes. The failure mode here is worse than there, because there are two ways to get
 * nothing -- Mocha matching no spec inside the host, and the host never starting at all -- and both
 * of them look like a green `npm run test:extension`.
 *
 * So these assertions are about the *harness*: that a real VS Code Desktop is running, that it is
 * the one pinned version, that this package was loaded into it as an extension under development,
 * and that the file asserting so was compiled rather than transpiled on the fly.
 *
 * This module imports `vscode` and is entitled to: it executes **inside** the Extension Host. The
 * rule that only `src/extension.ts` may name `vscode` (M2Db-2, Task 4) is about the modules that
 * ship -- the pure ones the plain-Node unit tier has to be able to load -- not about the tests that
 * run inside the host by construction.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import {
  PINNED_VSCODE_VERSION,
  packageManifest,
  satisfiesCaretRange,
} from "../support/extension-host";
import { PACKAGE_NAME, packageRoot } from "../support/package-tree";

describe("the Extension Host test harness", () => {
  it("is running inside a real VS Code Desktop, on the one pinned version", () => {
    // Non-negotiable, and the whole reason this file exists: if `runTest.ts` ever launched nothing,
    // `vscode` would not resolve and this suite would fail to load rather than pass quietly.
    assert.equal(typeof vscode.version, "string");
    assert.equal(
      vscode.version,
      PINNED_VSCODE_VERSION,
      "the host that ran is not the version this repository pins",
    );
  });

  it("runs a host that satisfies the API floor this package compiles against", () => {
    const range = (packageManifest()["engines"] as Record<string, string>)["vscode"];
    assert.ok(range !== undefined);
    assert.ok(satisfiesCaretRange(vscode.version, range), `${vscode.version} vs ${range}`);
  });

  it("loaded this package as the extension under development", () => {
    // `--extensionDevelopmentPath` is what makes the run a test *of this extension* rather than a
    // test of an empty editor that happens to have Mocha in it.
    const manifest = packageManifest() as { publisher: string; name: string };
    const id = `${manifest.publisher}.${manifest.name}`;
    const extension = vscode.extensions.getExtension(id);
    assert.ok(extension !== undefined, `the extension under development is not loaded: ${id}`);
    assert.equal(manifest.name, PACKAGE_NAME);
  });

  it("runs compiled JavaScript emitted from this package's TypeScript sources", () => {
    assert.equal(path.extname(__filename), ".js");
    assert.equal(
      path.relative(packageRoot(), __filename),
      path.join("out", "test", "integration", "harness.test.js"),
    );

    const source = path.join(packageRoot(), "src", "test", "integration", "harness.test.ts");
    assert.ok(fs.existsSync(source), `missing the source this test was compiled from: ${source}`);
  });
});
