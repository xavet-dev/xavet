/**
 * M2Db acceptance suite -- the TypeScript half that needs no editor and no service.
 *
 * **Acceptance responsibilities are split by language, never faked across the boundary.**
 * `tools/assessment/tests/test_m2db_acceptance.py` owns everything that is a property of the
 * repository, the packaging or the server: the frozen v1 corpus, the wire surface, the wheel, the
 * inventory guards. The TypeScript half owns everything a Python interpreter cannot observe, in two
 * files. This one holds what the sources, the manifest and the tracked files answer by themselves:
 *
 * * **ADR-0001's thin-client rules** -- no CLI prose is parsed, no normative document is writable,
 *   no Python assessment logic is reproduced here;
 * * **design decision 4** -- native VS Code UI only;
 * * **the M2Dc exclusions** -- no annotations, no VSIX build, no Remote SSH discovery, and no
 *   mutating call site.
 *
 * The **M2Db exit condition**, an observable flow over a real service, is
 * `../e2e/m2dbAcceptance.e2e.test.ts`.
 *
 * **Neither half may pass vacuously because the other covered it**, so each carries its own
 * synthetic-violation cases: over a clean tree, a guard that stopped looking and a guard that found
 * nothing produce the same green.
 *
 * What this file does not reach: anything that runs. A scan says which names the sources spell, not
 * what the extension does with them.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { execFileSync } from "node:child_process";

import { SERVER_MODULE, SERVICE_EXECUTABLE_NAME } from "../../service/resolve";
import { ARTIFACT_URI_SCHEME } from "../../views/artifactUri";
import { INTAKE_VIEW_ID } from "../../views/intakeView";
import { PLAN_VIEW_ID } from "../../views/planView";
import { SCOPE_VIEW_ID } from "../../views/scopeView";
import { WORKSPACE_VIEW_ID } from "../../views/workspaceView";
import { packageManifest } from "../support/extension-host";
import { withoutComments } from "../support/module-specifiers";
import { packageRoot, repositoryRoot, typeScriptSourcesUnder } from "../support/package-tree";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";

/** The CLI's overloaded name for the read-only plan view, which is `plan.show` here and nowhere a
 * method. Its absence is what keeps the rename from silently half-landing on the client side. */
const RENAMED_AWAY_METHOD = "plan.review";

/** The Python half of this milestone's acceptance evidence. Named, never imported. */
const PYTHON_ACCEPTANCE_SUITE = path.join(
  repositoryRoot(),
  "tools",
  "assessment",
  "tests",
  "test_m2db_acceptance.py",
);

/** The three ways an extension can open a webview -- design decision 4's whole subject. */
const WEBVIEW_APIS: readonly string[] = Object.freeze([
  "createWebviewPanel",
  "WebviewViewProvider",
  "registerWebviewViewProvider",
]);

/**
 * This module's own path, which every scan below excludes.
 *
 * Two of the scans are written over **all** of `src/**`, tests included -- a webview smuggled into a
 * test fixture is still a webview in this package -- and a scan that broad reaches the file doing
 * the scanning, which has to spell out every name it forbids in order to look for it. So the rule
 * is stated once and narrowly: *a guard's own statement of what it forbids is not an instance of
 * it*, and the exclusion is exactly one file. The case "excludes itself and nothing else" below pins
 * that half, so this can never quietly widen into an exemption for the whole test tier.
 */
const SCANNER = "src/test/unit/m2dbAcceptance.test.ts";

/** One module of this package: where it is, and what it says once its prose is stripped. */
interface Module {
  /** Repository-relative, `/`-separated, so a failure names something a reader can open. */
  readonly relative: string;
  /** The source with every comment replaced by a space: a *mention* of an API is not a use of it. */
  readonly code: string;
}

/** Every `.ts` module under `src/`, tests included, minus {@link SCANNER}. */
function allModules(): Module[] {
  const root = packageRoot();
  return typeScriptSourcesUnder(path.join(root, "src"))
    .map((file) => ({
      relative: path.relative(root, file).split(path.sep).join("/"),
      code: withoutComments(fs.readFileSync(file, "utf8")),
    }))
    .filter((module) => module.relative !== SCANNER);
}

/** Every `.ts` module under `src/`, this one included -- what the exclusion is measured against. */
function everyModule(): string[] {
  const root = packageRoot();
  return typeScriptSourcesUnder(path.join(root, "src")).map((file) =>
    path.relative(root, file).split(path.sep).join("/"),
  );
}

/** Every module that **ships** -- `src/**` minus the three test tiers, which ship in nothing. */
function shippedModules(): Module[] {
  return allModules().filter((module) => !module.relative.startsWith("src/test/"));
}

/** Which of `names` each module names, by module. Empty is the passing answer. */
function usesOf(modules: readonly Module[], names: readonly string[]): Record<string, string[]> {
  const found: Record<string, string[]> = {};
  for (const module of modules) {
    const hits = names.filter((name) => module.code.includes(name));
    if (hits.length > 0) {
      found[module.relative] = hits;
    }
  }
  return found;
}

/**
 * The repository's tracked files under `clients/`, so a guard judges *the repository*.
 *
 * `git ls-files`, never a filesystem walk: this package's directory also holds `node_modules/`, a
 * compiled `out/` and a downloaded Extension Host, none of which the repository contains and all of
 * which a walk would report as findings.
 */
function trackedClientFiles(): string[] {
  const listing = execFileSync("git", ["-C", repositoryRoot(), "ls-files", "-z", "clients/"], {
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  });
  const files = listing.split("\0").filter((name) => name.length > 0);
  // The anchor, here rather than in each caller: every guard built on this list is a *filter*, and
  // an empty listing -- a `git` that answered nothing, a repository root that moved -- would make
  // every one of them pass while judging nothing at all. The Python twin anchors its equivalent the
  // same way.
  assert.ok(
    files.some((name) => name === "clients/vscode/package.json"),
    `git ls-files reported ${String(files.length)} files under clients/ and not the manifest`,
  );
  return files;
}

/** This package's manifest, read from disk rather than from the editor's copy of it. */
function manifest(): Record<string, unknown> {
  return packageManifest();
}

// --------------------------------------------------------------------------
// ADR-0001: the extension is a thin client
// --------------------------------------------------------------------------

describe("ADR-0001: the extension shall not parse CLI prose", () => {
  it("can start exactly one kind of program, and it is not the CLI", () => {
    // The rule read through what the client is able to *execute*. `resolve.ts` is the only module
    // that decides, and its three branches end in the service executable or an interpreter running
    // the server module -- never `xavet`, whose answers are prose and tables meant for a person.
    assert.equal(SERVICE_EXECUTABLE_NAME, "xavet-service");
    assert.equal(SERVER_MODULE, "tools.assessment.workbench.protocol.server");

    const spawners = shippedModules().filter((module) => module.code.includes("child_process"));
    assert.deepEqual(
      spawners.map((module) => module.relative),
      ["src/service/process.ts"],
      "a second module can start a process, so the resolver is no longer the only decision",
    );
  });

  it("names no CLI module, verb or flag anywhere that ships", () => {
    // The CLI's own vocabulary. A client that had started to *drive* `xavet` would have to spell at
    // least one of these, and a client that had started to *read* its output would spell several.
    const cliVocabulary = [
      "tools.assessment.workbench.cli",
      "cli.main",
      "--format",
      "--actor",
      "--detected-at",
      "--profile",
    ];

    assert.deepEqual(usesOf(shippedModules(), cliVocabulary), {});
  });

  it("decodes what the service says with a JSON parser, in one module, and with nothing else", () => {
    // The positive half, and the one that makes the two above more than a list of absent strings:
    // everything this client knows arrives as a decoded NDJSON frame. One parser, one module.
    const parsers = usesOf(shippedModules(), ["JSON.parse"]);

    assert.deepEqual(Object.keys(parsers), ["src/protocol/framing.ts"]);
  });

  it("still finds a violation that is only there in prose, or the scan proves nothing", () => {
    // Non-vacuity, and specifically for the comment stripping: `views/model.ts` explains the parity
    // rule by naming `xavet --format json`, and a scan that counted that would have to be deleted
    // rather than debugged. So the same text is checked both ways.
    const mention = { relative: "synthetic", code: "// compare against xavet --format json\n" };
    const use = { relative: "synthetic", code: 'const argv = ["--format", "json"];\n' };

    assert.deepEqual(usesOf([{ ...mention, code: withoutComments(mention.code) }], ["--format"]), {});
    assert.deepEqual(usesOf([use], ["--format"]), { synthetic: ["--format"] });
  });
});

describe("ADR-0001: the extension shall not edit normative JSON/YAML directly", () => {
  it("holds no write API at all -- not a file write, not an edit, not a file system provider", () => {
    // Read-only has to be *unreachable*. The artifacts are shown through a
    // `TextDocumentContentProvider`, which the editor offers no way to save; a `FileSystemProvider`
    // or a `WorkspaceEdit` is exactly how that guarantee would be lost, so both are named here
    // rather than left to a reviewer's memory.
    const writeApis = [
      "writeFileSync",
      "writeFile",
      "appendFileSync",
      "appendFile",
      "createWriteStream",
      "mkdirSync",
      "rmSync",
      "unlinkSync",
      "renameSync",
      "copyFileSync",
      "fs.promises",
      "WorkspaceEdit",
      "applyEdit",
      "registerFileSystemProvider",
      "registerCustomEditorProvider",
    ];

    assert.deepEqual(usesOf(shippedModules(), writeApis), {});
  });

  it("registers the artifact documents as content, which is the read-only registration", () => {
    // Non-vacuity for the scan above: the absence of a write API means something only because the
    // documents are registered *some* way, and this is the way that cannot be written back.
    const extension = shippedModules().find((module) => module.relative === "src/extension.ts");
    assert.ok(extension !== undefined);
    assert.ok(extension.code.includes("registerTextDocumentContentProvider"));
    assert.equal(ARTIFACT_URI_SCHEME, "xavet-artifact");
  });

  it("still rejects a synthetic write", () => {
    const offender = { relative: "synthetic", code: 'fs.writeFileSync(path, "{}");\n' };

    assert.deepEqual(usesOf([offender], ["writeFileSync"]), { synthetic: ["writeFileSync"] });
  });
});

describe("ADR-0001: the extension shall not reproduce Python assessment logic", () => {
  it("computes no digest, so every content_hash it shows is the service's own", () => {
    // A recomputed hash would be a second implementation of an integrity check -- the clearest
    // possible case of assessment logic arriving in a client, and the one this plan's views are
    // most tempted by, since they render `content` and `content_hash` side by side.
    const hashing = ["node:crypto", 'require("crypto")', "createHash", "sha256", "sha-256"];

    assert.deepEqual(usesOf(shippedModules(), hashing), {});
  });

  it("carries no catalog, schema, rule set or fixture it could compute an assessment from", () => {
    // The other half, and the structural one: assessment logic needs inputs. This package tracks
    // TypeScript, one SVG, a manifest, a lockfile and a `tsconfig` -- no vocabulary, no criteria, no
    // applicability rules, no schemas, no expected-scope fixtures. There is nothing here to resolve
    // scope or judge a gate *from*, whatever any module were to try.
    const dataSuffixes = [".yaml", ".yml", ".schema.json", ".csv"];
    const offenders = trackedClientFiles().filter((name) =>
      dataSuffixes.some((suffix) => name.endsWith(suffix)),
    );

    assert.deepEqual(offenders, []);
  });

  it("names none of the assessment core's own modules", () => {
    // Reaching the core is the other way the boundary could be crossed: not by copying its logic
    // but by asking for it by name. The protocol is the only door, and it opens onto four M2Da
    // application services.
    const core = [
      "tools.assessment.resolver",
      "tools.assessment.applicability",
      "tools.assessment.assessment_planner",
      "tools.assessment.schema",
      "tools.assessment.compare",
      "tools.assessment.arxml",
    ];

    assert.deepEqual(usesOf(shippedModules(), core), {});
  });
});

// --------------------------------------------------------------------------
// Design decision 4: native VS Code UI only
// --------------------------------------------------------------------------

describe("design decision 4: native VS Code UI only", () => {
  it("opens no webview anywhere under src/**, tests included", () => {
    // ADR-0001 defers custom webviews until a native Tree View, editor or diff cannot represent the
    // requirement -- M3B/M4's question, not this plan's. Written as a scan so the deferral is an
    // invariant rather than an intention, and written over the *whole* tree because a webview in a
    // test fixture is still a webview in this package.
    assert.deepEqual(usesOf(allModules(), WEBVIEW_APIS), {});
  });

  it("finds a webview when there is one", () => {
    // Non-vacuity: with the tree clean, the scan above cannot on its own distinguish a working
    // guard from one whose walk found nothing.
    const offender = {
      relative: "synthetic",
      code: "const panel = vscode.window.createWebviewPanel(id, title, column);\n",
    };

    assert.deepEqual(usesOf([offender], WEBVIEW_APIS), { synthetic: ["createWebviewPanel"] });
  });

  it("excludes itself and nothing else, so the exemption cannot widen", () => {
    // The scan reaches the file doing the scanning, which must spell out every name it forbids in
    // order to look for it. That is the whole exemption, and this is what keeps it that size: one
    // file, this one, and every other module in the package still judged.
    const scanned = allModules().map((module) => module.relative);
    const exempt = everyModule().filter((relative) => !scanned.includes(relative));

    assert.deepEqual(exempt, [SCANNER]);
    assert.ok(scanned.includes("src/extension.ts"));
    assert.ok(scanned.includes("src/test/integration/smoke.test.ts"));
  });

  it("shows its trees and documents through the native APIs instead", () => {
    // The positive statement the absence above is worth having: four Tree Views and one virtual
    // document scheme, all of them the editor's own.
    const extension = shippedModules().find((module) => module.relative === "src/extension.ts");
    assert.ok(extension !== undefined);
    assert.ok(extension.code.includes("registerTreeDataProvider"));
    assert.ok(extension.code.includes("registerTextDocumentContentProvider"));

    const views = (manifest()["contributes"] as Record<string, unknown>)["views"] as Record<
      string,
      readonly { id: string }[]
    >;
    assert.deepEqual(
      (views["xavet"] ?? []).map((view) => view.id).sort(),
      [WORKSPACE_VIEW_ID, INTAKE_VIEW_ID, SCOPE_VIEW_ID, PLAN_VIEW_ID].sort(),
    );
  });
});

// --------------------------------------------------------------------------
// The M2Dc exclusions are absent
// --------------------------------------------------------------------------

describe("the M2Dc exclusions are absent", () => {
  it("constructs no mutating method name, anywhere that ships", () => {
    // `M2DC_MUTATING_METHODS` is **imported**, never restated: this side of the boundary has one
    // home for it (`src/test/support/protocol-methods.ts`) and another copy here would be another
    // place for it to go stale. The Python acceptance suites restate it on purpose, which is a
    // different rule and stated there. The test tier is excluded from the scan because that home
    // is in it -- a list has to be written down somewhere to be checked against.
    assert.deepEqual(
      usesOf(shippedModules(), [...M2DC_MUTATING_METHODS, RENAMED_AWAY_METHOD]),
      {},
    );
  });

  it("does name the five it may, so the scan above is not vacuous", () => {
    // The mirror image. A scan finding no mutating name proves nothing if the shipped tree names no
    // method at all -- which is exactly what a broken walk or an over-eager comment stripper looks
    // like from here.
    const readOnly = usesOf(shippedModules(), V1_READ_ONLY_METHODS);

    assert.ok(Object.keys(readOnly).length >= 4, JSON.stringify(readOnly));
    for (const method of V1_READ_ONLY_METHODS) {
      assert.ok(
        Object.values(readOnly).some((hits) => hits.includes(method)),
        `${method} is named by nothing that ships`,
      );
    }
  });

  it("annotates nothing: no decorations, no diagnostics, no comment threads", () => {
    // M2Dc's review surface. All three are how an editor writes *onto* an assessor's document, and
    // all three would be a judgement this client is not allowed to make.
    const annotationApis = [
      "createTextEditorDecorationType",
      "setDecorations",
      "createDiagnosticCollection",
      "DiagnosticCollection",
      "createCommentController",
      "CommentController",
      "registerCodeLensProvider",
      "CodeLens",
    ];

    assert.deepEqual(usesOf(allModules(), annotationApis), {});
  });

  it("builds no VSIX", () => {
    // M2Dc packaging. The manifest declares no packaging tool and no script that would run one, and
    // the repository tracks no built artifact -- the Python suite bans `.vsix` from the wheel and
    // this bans it from the client, which is the half a wheel member list cannot see.
    const declared = manifest();
    const dependencies = {
      ...((declared["devDependencies"] ?? {}) as Record<string, string>),
      ...((declared["dependencies"] ?? {}) as Record<string, string>),
    };
    for (const name of Object.keys(dependencies)) {
      assert.ok(!name.includes("vsce"), `${name} is a VSIX packaging tool`);
    }

    const scripts = (declared["scripts"] ?? {}) as Record<string, string>;
    for (const [name, body] of Object.entries(scripts)) {
      assert.ok(!body.includes("vsce") && !body.includes("vsix"), `${name} packages a VSIX: ${body}`);
    }

    assert.deepEqual(trackedClientFiles().filter((name) => name.endsWith(".vsix")), []);
  });

  it("discovers no remote: this plan places the service locally and says so", () => {
    // Local versus Remote SSH extension placement is an M2Dc design question. Declaring an
    // `extensionKind` would be answering it, and reading the remote authority would be acting on
    // the answer.
    assert.equal(manifest()["extensionKind"], undefined);

    const remoteApis = [
      "remoteName",
      "vscode-remote",
      "resolveRemoteAuthority",
      "RemoteAuthority",
      "registerRemoteAuthorityResolver",
    ];
    assert.deepEqual(usesOf(shippedModules(), remoteApis), {});
  });
});

// --------------------------------------------------------------------------
// The split by language, stated from this side
// --------------------------------------------------------------------------

describe("the acceptance evidence is split by language", () => {
  it("names the Python half rather than duplicating it", () => {
    // This module asserts nothing about the wheel, the frozen corpus or the registry: a TypeScript
    // test could only do so by reading files and calling it evidence about a Python program. The
    // claim made here is the one this side can make -- that the other half exists and is about what
    // it says it is about.
    assert.ok(fs.existsSync(PYTHON_ACCEPTANCE_SUITE), PYTHON_ACCEPTANCE_SUITE);

    const text = fs.readFileSync(PYTHON_ACCEPTANCE_SUITE, "utf8");
    for (const subject of ["frozen", "wheel", "m2dbAcceptance", "no mutating method"]) {
      assert.ok(text.includes(subject), subject);
    }
  });
});
