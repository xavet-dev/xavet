/**
 * The one pinned Extension Host version, and the range arithmetic that keeps it honest.
 *
 * M2Db-2 design decision 10: `engines.vscode` is a **technical API floor**, not a support-matrix
 * claim, and CI runs the Extension Host suite on exactly **one** pinned VS Code version. The
 * roadmap's "supported VS Code Desktop version range" is M2Dc's question, not this plan's.
 *
 * The constant lives here rather than in `runTest.ts` for two reasons. The launcher imports
 * `@vscode/test-electron`, which drags in an HTTP/zip dependency graph that has no business being
 * loaded by the plain-Node unit tier; and the unit tier is precisely where the version has to be
 * checkable, because the assertion that `engines.vscode` and the pinned host agree must run in the
 * fast suite rather than only inside the host it is describing.
 */

import * as fs from "node:fs";
import * as path from "node:path";

import { packageRoot } from "./package-tree";

/**
 * The single VS Code Desktop version CI downloads and runs the Extension Host suite on.
 *
 * Kept equal to the `@types/vscode` pin on purpose: the API this extension compiles against and
 * the API it is executed against are then the same API, so a typecheck that passes cannot be
 * describing a host that does not exist.
 */
export const PINNED_VSCODE_VERSION = "1.134.0";

/** The environment variable that relocates the whole Extension Host cache. */
export const CACHE_PATH_VARIABLE = "XAVET_VSCODE_TEST_CACHE";

/**
 * Where `@vscode/test-electron` downloads that version to, and keeps the host's profile.
 *
 * Passed explicitly rather than left to the library's cwd-relative default. CI invokes
 * `npm --prefix clients/vscode ...` from the repository root while a developer runs from the
 * package directory, so the default would put the multi-hundred-megabyte download in two different
 * places -- and a single anchored `.gitignore` entry can only be correct if there is one location.
 *
 * `XAVET_VSCODE_TEST_CACHE` overrides it, in the spirit of the e2e suite's `XAVET_SERVICE` /
 * `XAVET_CLI`: one knob, for the one environment that needs it. VS Code's main process opens a unix
 * domain socket inside its user-data directory, and a unix socket path is capped near 104 bytes on
 * both macOS and Linux -- so a checkout under a deep enough path (a git worktree beneath another
 * worktree, say) cannot start the editor at all. Relocating the cache is the whole fix, and it is
 * one variable rather than a second knob for the profile because the profile lives *in* the cache.
 */
export function extensionHostCachePath(env: NodeJS.ProcessEnv = process.env): string {
  const override = env[CACHE_PATH_VARIABLE];
  if (override !== undefined && override !== "") {
    return path.resolve(override);
  }
  return path.join(packageRoot(), ".vscode-test");
}

/** Set to `1` by a person who wants the windows on this screen now. */
export const OPEN_WINDOWS_VARIABLE = "XAVET_OPEN_VSCODE_WINDOWS";

/**
 * Why the Extension Host suite must not start here, or `null` when it may.
 *
 * It opens real VS Code windows, and they come up in front of whatever a person is working on. So it
 * runs where the screen is nobody's -- CI, which sets `CI` and has a virtual display -- or where
 * somebody asked for it by name. `CI=false` and `CI=0` are how a person switches the first one off.
 */
export function windowRefusal(env: NodeJS.ProcessEnv): string | null {
  const ci = (env["CI"] ?? "").toLowerCase();
  if (!["", "0", "false"].includes(ci) || env[OPEN_WINDOWS_VARIABLE] === "1") {
    return null;
  }
  return (
    "The Extension Host suite was not started: it opens VS Code windows over the work on this " +
    "screen, twice. It runs in CI. The ordinary checks open no window: `npm test` and " +
    `\`npm run test:e2e\`. To run it here all the same, set ${OPEN_WINDOWS_VARIABLE}=1.`
  );
}

/** Run `launch`, or reject with {@link windowRefusal}'s sentence without having called it. */
export async function launchUnlessRefused(
  env: NodeJS.ProcessEnv,
  launch: () => Promise<void>,
): Promise<void> {
  const refusal = windowRefusal(env);
  if (refusal !== null) {
    throw new Error(refusal);
  }
  await launch();
}

/** This package's parsed manifest. */
export function packageManifest(): Record<string, unknown> {
  return JSON.parse(fs.readFileSync(path.join(packageRoot(), "package.json"), "utf8")) as Record<
    string,
    unknown
  >;
}

/** A `major.minor.patch` version split into numbers; `undefined` for anything else. */
function parseVersion(version: string): [number, number, number] | undefined {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(version);
  if (match === null) {
    return undefined;
  }
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

/**
 * Whether `version` satisfies the caret range `range` (`^1.134.0`).
 *
 * Deliberately hand-written and deliberately narrow: it accepts only the one range form this
 * package declares, and refuses everything else rather than guessing. The alternative is to reach
 * for `semver`, which is a *transitive* dependency of `@vscode/test-electron` and nothing this
 * package declares -- importing it would make a manifest invariant depend on another package's
 * dependency graph staying the shape it happens to have today.
 */
export function satisfiesCaretRange(version: string, range: string): boolean {
  if (!range.startsWith("^")) {
    throw new Error(`not a caret range: ${range}`);
  }
  const floor = parseVersion(range.slice(1));
  const actual = parseVersion(version);
  if (floor === undefined || actual === undefined) {
    throw new Error(`unsupported version form in ${range} / ${version}`);
  }
  if (actual[0] !== floor[0]) {
    return false;
  }
  if (actual[1] !== floor[1]) {
    return actual[1] > floor[1];
  }
  return actual[2] >= floor[2];
}
