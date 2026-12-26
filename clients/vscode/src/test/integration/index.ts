/**
 * The Mocha driver that runs **inside** the Extension Host.
 *
 * `@vscode/test-electron` needs two entry points and they do different jobs. `runTest.ts` is the
 * *launcher*: it runs under ordinary Node, downloads the pinned VS Code and starts it. This module
 * is what `extensionTestsPath` points at, and VS Code `require`s it in the extension host process
 * and calls the `run()` it exports. Only code loaded this way can see the `vscode` API, which is
 * why the integration specs are gathered here rather than by the CLI Mocha that `npm test` uses.
 *
 * Mocha is constructed programmatically on purpose. The CLI reads `package.json`'s `mocha` block,
 * whose `spec` points at `out/test/unit/**` -- loading that config here would run the plain-Node
 * unit tier inside the editor, where several of its assertions are about a world that no longer
 * applies. The programmatic constructor reads no config file at all.
 */

import Mocha = require("mocha");

import { compiledSpecs, suiteRefusal } from "../support/host-suite";

/**
 * Run the Extension Host suite, resolving on success and rejecting on any failure.
 *
 * Rejecting is the contract `@vscode/test-electron` documents: a resolved promise is reported to
 * the launcher as a passing run, so swallowing failures here would turn every red suite green.
 *
 * The two decisions -- an empty spec list is a failure, and a non-zero failure count is a failure --
 * are `support/host-suite.ts`'s {@link suiteRefusal}, because they are the point at which red
 * becomes green and this function can only be called from inside a running editor.
 */
export function run(): Promise<void> {
  const specs = compiledSpecs(__dirname);
  const empty = suiteRefusal(__dirname, specs, 0);
  if (empty !== null) {
    return Promise.reject(empty);
  }

  const mocha = new Mocha({ ui: "bdd", color: false, timeout: 60_000 });
  for (const spec of specs) {
    mocha.addFile(spec);
  }

  return new Promise<void>((resolve, reject) => {
    try {
      mocha.run((failures) => {
        const refusal = suiteRefusal(__dirname, specs, failures);
        if (refusal !== null) {
          reject(refusal);
        } else {
          resolve();
        }
      });
    } catch (error: unknown) {
      reject(error instanceof Error ? error : new Error(String(error)));
    }
  });
}
