/**
 * Locating this package's *source* tree from a *compiled* test.
 *
 * Mocha runs `out/test/unit/**\/*.test.js`, so `__dirname` is inside `out/`. Every guard that reads
 * source text -- the headless guarantee in `headless.test.ts`, and from task 10 the shared framing
 * fixtures -- has to climb back out to the package root rather than assume a working directory. A
 * test that resolved its inputs relative to `process.cwd()` would pass from `clients/vscode/` and
 * silently scan nothing from the repository root.
 */

import * as fs from "node:fs";
import * as path from "node:path";

/** This package's `name`, used to prove the root we climbed to is the one we meant. */
export const PACKAGE_NAME = "xavet-vscode-client";

/**
 * The directory holding this package's `package.json`, found by climbing from the compiled file.
 *
 * Throws rather than returning a fallback: a client that cannot find its own root has no honest
 * answer, and a silent fallback is exactly how a conformance suite starts scanning an empty tree.
 */
export function packageRoot(): string {
  let dir = __dirname;
  for (;;) {
    const manifest = path.join(dir, "package.json");
    if (fs.existsSync(manifest)) {
      const name: unknown = JSON.parse(fs.readFileSync(manifest, "utf8")).name;
      if (name === PACKAGE_NAME) {
        return dir;
      }
    }
    const parent = path.dirname(dir);
    if (parent === dir) {
      throw new Error(`no ${PACKAGE_NAME} package.json above ${__dirname}`);
    }
    dir = parent;
  }
}

/** The protocol layer's source directory -- the scope of the headless guarantee. */
export function protocolSourceDir(): string {
  return path.join(packageRoot(), "src", "protocol");
}

/**
 * The repository root, reached from this package rather than from `process.cwd()`.
 *
 * The conformance corpus lives on the *server* side of the contract
 * (`tools/assessment/workbench/protocol/`) and is loaded from here unchanged: two implementations
 * reading two copies of the fixtures would be two contracts that merely started out equal. The
 * anchor is the protocol package's own directory rather than a `.git` marker, because what this
 * function is actually asked for is "where is the contract?", and a `.git` that resolved while the
 * contract had moved would answer the wrong question confidently.
 */
export function repositoryRoot(): string {
  const root = path.resolve(packageRoot(), "..", "..");
  const anchor = path.join(root, "tools", "assessment", "workbench", "protocol");
  if (!fs.existsSync(anchor)) {
    throw new Error(`no protocol package at ${anchor}; the repository layout moved beneath this client`);
  }
  return root;
}

/** The server-side protocol package -- the single home of the schemas and the fixture corpus. */
export function protocolPackageDir(): string {
  return path.join(repositoryRoot(), "tools", "assessment", "workbench", "protocol");
}

/** The committed JSON Schemas of the `xavet/1` contract. */
export function protocolSchemasDir(): string {
  return path.join(protocolPackageDir(), "schemas");
}

/** The three framing fixture categories, which the contract keeps apart because their expected
 * outcomes differ: a decoded frame, a specific refusal, and silence. */
export type FramingCategory = "accept" | "reject" | "eof-tail";

/**
 * The directory holding one framing fixture category, verified to exist.
 *
 * Throwing is the point. Every conformance case below is generated from a directory listing, so a
 * moved or renamed corpus would otherwise turn the whole suite into zero silently-passing tests --
 * the exact failure mode a shared corpus exists to rule out.
 */
export function framingFixtureDir(category: FramingCategory): string {
  const dir = path.join(protocolPackageDir(), "fixtures", "framing", category);
  if (!fs.existsSync(dir) || !fs.statSync(dir).isDirectory()) {
    throw new Error(`no framing fixtures at ${dir}`);
  }
  return dir;
}

/** Every `.bin` fixture name in one category, in a stable order. */
export function framingFixtureNames(category: FramingCategory): string[] {
  return fs
    .readdirSync(framingFixtureDir(category))
    .filter((name) => name.endsWith(".bin"))
    .sort();
}

/** One framing fixture's exact bytes. */
export function framingFixture(category: FramingCategory, name: string): Buffer {
  return fs.readFileSync(path.join(framingFixtureDir(category), name));
}

/**
 * Every `.ts` file under `dir`, recursively, as absolute paths in a stable order.
 *
 * `.d.ts` files are included: a declaration file naming `vscode` would import the API's types just
 * as effectively as a value import would.
 */
export function typeScriptSourcesUnder(dir: string): string[] {
  return filesUnder(dir, ".ts");
}

/**
 * Every file under `dir` whose name ends with `suffix`, recursively, sorted.
 *
 * One walk rather than two: the source scan above and the Extension Host driver's `*.test.js`
 * discovery (`host-suite.ts`) were the same seven lines differing only in the suffix, and a stable
 * order is what makes both of them repeatable.
 */
export function filesUnder(dir: string, suffix: string): string[] {
  const found: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      found.push(...filesUnder(full, suffix));
    } else if (entry.isFile() && entry.name.endsWith(suffix)) {
      found.push(full);
    }
  }
  return found.sort();
}
