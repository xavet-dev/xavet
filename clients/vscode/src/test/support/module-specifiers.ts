/**
 * Extracting the module specifiers a TypeScript source depends on.
 *
 * This is the shared scanner behind the source-level guards of this package: the original one
 * (**no module under `src/protocol/` may import `vscode`**), the `vscode`/`node:crypto`/`node:fs`
 * bans the M2Db-2 tiers add over `src/service/`, `src/activation/` and `src/views/`, and the scans
 * that pin a read-only client by looking for `WorkspaceEdit` and friends. Three exports carry it:
 * {@link withoutComments} strips comments so a *mention* is never read as a use,
 * {@link moduleSpecifiers} lists every module a source names, and {@link vsCodeImports} narrows
 * that list to the editor API.
 *
 * Every one of those claims is deliberately about *imports* and not about the package's dependency
 * list, because M2Db-2 adds `@types/vscode` and `@vscode/test-electron` to this same `package.json`.
 * A package-level ban would turn a required suite red the moment the next plan starts; scoping to
 * imports is both narrower in blast radius and the stronger claim, since it keeps holding after
 * those dependencies exist.
 *
 * A regex scan, not a parse: the alternative is the TypeScript compiler API, which would make a
 * repository invariant depend on the compiler's AST shape across versions. The forms below are the
 * complete set of ways a CommonJS/ES module can name another module, and `moduleSpecifiers` is
 * proved against every one of them in `headless.test.ts`.
 */

/**
 * Each pattern captures a module specifier in group 1.
 *
 * Order is irrelevant -- the results are collected into a set -- but coverage is not. In order:
 * `import ... from "x"` / `export ... from "x"` (including `import type`), the bare side-effect
 * `import "x"`, the dynamic `import("x")`, and `require("x")`.
 */
const SPECIFIER_PATTERNS: readonly RegExp[] = [
  /\b(?:import|export)\b[\s\S]*?\bfrom\s*["']([^"']+)["']/g,
  /\bimport\s+["']([^"']+)["']/g,
  /\bimport\s*\(\s*["']([^"']+)["']\s*\)/g,
  /\brequire\s*\(\s*["']([^"']+)["']\s*\)/g,
];

/**
 * What the scanner has to recognise to know where a comment starts.
 *
 * The alternation order is what makes it correct rather than nearly correct: a **string** is
 * matched *before* a line comment, so the two slashes inside `"https://example"` are consumed as
 * part of the literal and cannot open a comment. The naive version -- which recognised only the two
 * comment forms -- blanked the remainder of any line containing such a URL, silently blinding every
 * broad source scan built on this helper.
 *
 * In order: a block comment, a line comment, a double-quoted string, a single-quoted string, a
 * template literal. Each string form allows backslash escapes, so an embedded quote does not end it.
 */
const CODE_OR_COMMENT_PATTERN = new RegExp(
  [
    "/\\*[\\s\\S]*?\\*/", // a block comment, JSDoc included
    "//[^\\n]*", // a line comment
    '"(?:\\\\[\\s\\S]|[^"\\\\\\n])*"', // a double-quoted string
    "'(?:\\\\[\\s\\S]|[^'\\\\\\n])*'", // a single-quoted string
    "`(?:\\\\[\\s\\S]|[^`\\\\])*`", // a template literal, newlines and all
  ].join("|"),
  "g",
);

/**
 * `source` with every comment replaced by a space, and every string literal left exactly as it was.
 *
 * Exported because a *mention* of a name is not a use of it, and this client's guards keep needing
 * that distinction outside of imports too: explaining in prose why a read-only view reaches for no
 * `WorkspaceEdit` must not be the thing that trips the scan looking for one.
 *
 * Not a parser, and it does not need to be: the one construct that could still fool it is a regular
 * expression literal containing an unbalanced quote, which no module in this package has and which
 * would at worst hide a specifier rather than invent one.
 */
export function withoutComments(source: string): string {
  return source.replace(CODE_OR_COMMENT_PATTERN, (matched) =>
    matched.startsWith("//") || matched.startsWith("/*") ? " " : matched,
  );
}

/** Every module specifier `source` names, comments excluded, in first-seen order. */
export function moduleSpecifiers(source: string): string[] {
  const code = withoutComments(source);
  const found = new Set<string>();
  for (const pattern of SPECIFIER_PATTERNS) {
    // `matchAll` needs the `g` flag and leaves `lastIndex` alone, so the shared literals above stay
    // safe to reuse across calls.
    for (const match of code.matchAll(pattern)) {
      const specifier = match[1];
      if (specifier !== undefined) {
        found.add(specifier);
      }
    }
  }
  return [...found];
}

/**
 * The specifiers in `source` that resolve to the VS Code extension API.
 *
 * `vscode` itself and any subpath of it; nothing else. `vscode-languageclient` and a relative
 * `./vscode-helpers` are ordinary modules that happen to share a prefix, and treating them as
 * violations would make the guard a naming policy rather than a dependency one.
 */
export function vsCodeImports(source: string): string[] {
  return moduleSpecifiers(source).filter(
    (specifier) => specifier === "vscode" || specifier.startsWith("vscode/"),
  );
}
