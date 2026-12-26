/**
 * The two decisions the Extension Host driver makes, held where a test can reach them.
 *
 * `src/test/integration/index.ts` is the single point at which a red suite becomes a green run:
 * VS Code reports whatever its `run()` resolves with, so a driver that swallowed failures -- or one
 * that found no specs and resolved anyway -- would turn the whole tier into a formality. Neither
 * branch could be asserted while it lived inside `run()`, because that function can only be called
 * from inside a running editor and constructs Mocha on the way.
 *
 * So the *decisions* live here, as pure functions over their inputs, and `index.ts` is left with
 * the wiring. Nothing in this module imports Mocha or `vscode`.
 */

import { filesUnder } from "./package-tree";

/** Every `*.test.js` beneath `dir`, recursively, in a stable order. */
export function compiledSpecs(dir: string): string[] {
  return filesUnder(dir, ".test.js");
}

/**
 * Why this run must not be reported as a pass, or `null` when it may be.
 *
 * An empty spec list is a failure, for the reason `package.json`'s `failZero` exists on the unit
 * side: a harness that matched nothing is indistinguishable from one that passed, and this one has
 * two ways to match nothing -- a build that did not run, and a path pointing at the wrong directory.
 */
export function suiteRefusal(
  directory: string,
  specs: readonly string[],
  failures: number,
): Error | null {
  if (specs.length === 0) {
    return new Error(`no compiled integration specs under ${directory}`);
  }
  if (failures > 0) {
    return new Error(
      `${String(failures)} Extension Host test${failures === 1 ? "" : "s"} failed`,
    );
  }
  return null;
}
