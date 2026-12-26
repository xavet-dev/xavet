/**
 * The headless guarantee: **no module under `src/protocol/` imports `vscode`**.
 *
 * M2Db-1 deliberately ships a client with no VS Code API dependency, because a contract frozen
 * without an independent consumer is a contract that is merely self-consistent. The guarantee is
 * enforced here rather than assumed, and it is scoped to *imports under `src/protocol/`* rather
 * than to this package's dependency list: M2Db-2 legitimately adds `@types/vscode` and
 * `@vscode/test-electron` to this same `package.json`, so a package-level ban would turn a required
 * suite red the moment the next plan starts. Scoping to imports is also the stronger claim -- it
 * keeps holding once the VS Code layer exists alongside the protocol layer.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { moduleSpecifiers, vsCodeImports, withoutComments } from "../support/module-specifiers";
import { packageRoot, protocolSourceDir, typeScriptSourcesUnder } from "../support/package-tree";

describe("the protocol layer's headless guarantee", () => {
  it("scans a protocol source directory that actually exists", () => {
    // A moved or renamed directory must fail loudly. The alternative -- treating "absent" as
    // "clean" -- is how a guard quietly stops guarding anything.
    const dir = protocolSourceDir();
    assert.ok(fs.existsSync(dir), `protocol sources are not where the guard looks: ${dir}`);
    assert.ok(fs.statSync(dir).isDirectory(), `${dir} is not a directory`);
  });

  it("finds no vscode import in any protocol module", () => {
    const offenders: Record<string, string[]> = {};
    for (const file of typeScriptSourcesUnder(protocolSourceDir())) {
      const hits = vsCodeImports(fs.readFileSync(file, "utf8"));
      if (hits.length > 0) {
        offenders[path.relative(packageRoot(), file)] = hits;
      }
    }
    assert.deepEqual(offenders, {});
  });

  it("walks a populated directory, so an empty result means an empty tree", () => {
    // Non-vacuity for the walker itself: pointed at a directory that certainly holds sources, it
    // must return them, so a clean scan above is evidence of clean code rather than of a broken
    // walk. It stays pointed at the support modules now that `framing.ts` exists, because the
    // protocol layer is meant to be *small* -- a guard whose non-vacuity depends on the tree it
    // guards being non-empty stops holding the moment that tree is legitimately empty again.
    const support = typeScriptSourcesUnder(path.join(packageRoot(), "src", "test", "support"));
    assert.ok(support.length >= 2, `expected the support modules, found ${support.length}`);
    assert.ok(support.every((file) => file.endsWith(".ts")));
    assert.deepEqual([...support].sort(), support, "results are not in a stable order");
  });
});

describe("the vscode-import detector", () => {
  const flagged: ReadonlyArray<readonly [string, string]> = [
    ["namespace import", 'import * as vscode from "vscode";'],
    ["named import", "import { window } from 'vscode';"],
    ["default import", 'import vscode from "vscode";'],
    ["type-only import", 'import type { ExtensionContext } from "vscode";'],
    ["side-effect import", 'import "vscode";'],
    ["dynamic import", 'const api = await import("vscode");'],
    ["typeof import", 'type Api = typeof import("vscode");'],
    ["require", 'const vscode = require("vscode");'],
    ["re-export", 'export * from "vscode";'],
    ["named re-export", 'export { window } from "vscode";'],
    ["subpath", 'import { x } from "vscode/lib/something";'],
  ];

  for (const [label, source] of flagged) {
    it(`flags a ${label}`, () => {
      // Non-vacuity: every form the language offers for naming a module is caught, so the guard
      // above cannot be evaded by spelling the import differently.
      assert.ok(vsCodeImports(source).length > 0, `not flagged: ${source}`);
    });
  }

  const ignored: ReadonlyArray<readonly [string, string]> = [
    ["a line comment mentioning vscode", '// the vscode API is M2Db-2\nimport * as fs from "node:fs";'],
    ["a block comment mentioning vscode", '/* import * as vscode from "vscode"; */'],
    ["a differently named package", 'import { X } from "vscode-languageclient";'],
    ["a relative module with a similar name", 'import { X } from "./vscode-helpers";'],
    ["an unrelated module", 'import * as fs from "node:fs";'],
  ];

  for (const [label, source] of ignored) {
    it(`ignores ${label}`, () => {
      assert.deepEqual(vsCodeImports(source), []);
    });
  }

  it("does not read a URL inside a string literal as the start of a comment", () => {
    // The defect this was fixed for. The naive stripper matched `//` anywhere, so the two slashes
    // in `"https://…"` opened a comment and everything after them on that line was blanked --
    // silently blinding every broad source scan built on this helper, including the read-only
    // guards that look for a `WorkspaceEdit` or a `createWebviewPanel`.
    const source = 'const docs = "https://example.test/spec"; import * as vscode from "vscode";';

    assert.deepEqual(withoutComments(source), source);
    assert.deepEqual(vsCodeImports(source), ["vscode"]);
  });

  it("keeps every string form intact, and still removes the comments around them", () => {
    const source = [
      "const single = 'a // b';",
      "const template = `a // b`;",
      'const escaped = "a \\" // b";',
      "// a whole line of nothing",
      "/* and a block */",
      'import { x } from "vscode";',
    ].join("\n");

    const stripped = withoutComments(source);

    assert.ok(stripped.includes("'a // b'"), stripped);
    assert.ok(stripped.includes("`a // b`"), stripped);
    assert.ok(!stripped.includes("a whole line of nothing"), stripped);
    assert.ok(!stripped.includes("and a block"), stripped);
    assert.deepEqual(vsCodeImports(source), ["vscode"]);
  });

  it("still hides a mention of a module that is only in a comment", () => {
    // The property the helper exists for in the first place, restated after the fix: explaining in
    // prose why a read-only view reaches for no editor API must not trip the scan looking for one.
    assert.deepEqual(vsCodeImports('// import * as vscode from "vscode";'), []);
    assert.deepEqual(vsCodeImports('/*\n * import { window } from "vscode";\n */'), []);
  });

  it("reports every specifier a module names", () => {
    const source = [
      'import * as fs from "node:fs";',
      'import { join } from "node:path";',
      'const mocha = require("mocha");',
      'export * from "./framing";',
    ].join("\n");

    assert.deepEqual(
      [...moduleSpecifiers(source)].sort(),
      ["./framing", "mocha", "node:fs", "node:path"],
    );
  });
});
