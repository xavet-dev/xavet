/**
 * The VS Code extension manifest, asserted rather than assumed (M2Db-2, Task 1).
 *
 * This package stopped being "a headless protocol client" the moment `engines.vscode` appeared in
 * it. Everything below is a property of `package.json` and its immediate neighbours -- the pinned
 * Extension Host version, the Activity Bar container, the ignore lists -- and every one of them is
 * the kind of claim that is silently true until the day it is silently false. They are checked in
 * the *unit* tier deliberately: none of them needs a running editor, and a manifest error that only
 * an Extension Host run can find is a manifest error found ten minutes late.
 *
 * What is **not** here: the four `contributes.views` entries (Tasks 6-8), the configuration block
 * (Task 2), the commands (Task 5) and `capabilities.untrustedWorkspaces` (Task 4). Task 1 owns the
 * container, the identity, the harness and the CI wiring; see the plan's *`contributes` ownership*
 * table.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { STATE_CONTEXT_KEY, WORKBENCH_STATE_KINDS } from "../../commands/table";
import {
  CACHE_PATH_VARIABLE,
  OPEN_WINDOWS_VARIABLE,
  PINNED_VSCODE_VERSION,
  extensionHostCachePath,
  launchUnlessRefused,
  packageManifest,
  satisfiesCaretRange,
} from "../support/extension-host";
import { withoutComments } from "../support/module-specifiers";
import { packageRoot, repositoryRoot } from "../support/package-tree";

interface Manifest {
  description: string;
  main: string;
  displayName: string;
  publisher: string;
  activationEvents: string[];
  engines: Record<string, string>;
  scripts: Record<string, string>;
  devDependencies: Record<string, string>;
  contributes: {
    viewsContainers: {
      activitybar: Array<{ id: string; title: string; icon: string }>;
    };
    views: Record<string, Array<{ id: string; name: string }>>;
    viewsWelcome?: Array<{ view: string; when: string; contents: string }>;
  };
}

function manifest(): Manifest {
  return packageManifest() as unknown as Manifest;
}

describe("the VS Code API version this package targets", () => {
  it("pins @types/vscode to an exact version", () => {
    // Exact, like every other dev dependency here: a floating type package would let the API
    // surface this extension compiles against move without a commit.
    const pinned = manifest().devDependencies["@types/vscode"];
    assert.ok(pinned !== undefined, "@types/vscode is not declared");
    assert.match(pinned, /^\d+\.\d+\.\d+$/, `@types/vscode must be pinned exactly, found ${pinned}`);
  });

  it("declares engines.vscode as the floor of exactly that API", () => {
    // `engines.vscode` is a *technical API floor* -- the oldest host whose API this code is written
    // against -- and is explicitly **not** a support-matrix claim; the supported range is M2Dc's.
    // Deriving it from the `@types/vscode` pin is what stops the two drifting: a typecheck against
    // 1.134's API while claiming to run on 1.90 would compile and then fail in the field.
    const { engines, devDependencies } = manifest();
    assert.equal(engines["vscode"], `^${devDependencies["@types/vscode"]}`);
  });

  it("runs its Extension Host suite on one pinned version that satisfies that floor", () => {
    const range = manifest().engines["vscode"];
    assert.ok(range !== undefined);
    assert.ok(
      satisfiesCaretRange(PINNED_VSCODE_VERSION, range),
      `the pinned host ${PINNED_VSCODE_VERSION} does not satisfy engines.vscode ${range}`,
    );
  });

  it("judges caret ranges rather than merely accepting them", () => {
    // Non-vacuity for the check above: an assertion that says yes to everything says nothing.
    assert.equal(satisfiesCaretRange("1.134.0", "^1.134.0"), true);
    assert.equal(satisfiesCaretRange("1.135.2", "^1.134.0"), true);
    assert.equal(satisfiesCaretRange("1.134.1", "^1.134.0"), true);
    assert.equal(satisfiesCaretRange("1.133.9", "^1.134.0"), false);
    assert.equal(satisfiesCaretRange("1.134.0", "^1.134.1"), false);
    assert.equal(satisfiesCaretRange("2.0.0", "^1.134.0"), false);
    assert.throws(() => satisfiesCaretRange("1.134.0", ">=1.134.0"), /not a caret range/);
    assert.throws(() => satisfiesCaretRange("stable", "^1.134.0"), /unsupported version form/);
  });
});

describe("the extension identity this package now declares", () => {
  it("names an entry point, a publisher and a display name", () => {
    const { main, publisher, displayName } = manifest();
    assert.equal(main, "./out/extension.js");
    assert.ok(publisher.length > 0, "an extension manifest needs a publisher to have an identity");
    assert.ok(displayName.length > 0);
  });

  it("compiles that entry point into the build output the manifest points at", () => {
    // `main` is a path VS Code resolves at activation, so a manifest naming a file `tsc` does not
    // emit is a manifest that only fails once a host tries to load it.
    const entry = path.join(packageRoot(), manifest().main);
    assert.ok(fs.existsSync(entry), `main points at a file the build does not produce: ${entry}`);
  });

  it("activates on startup rather than on a contribution that does not exist yet", () => {
    // Design decision 6: an *untrusted* workspace must still activate, so the extension can say
    // that trust is required. An activation event tied to a view would never fire there, because
    // the trust gate is exactly what stops the views being registered.
    assert.deepEqual(manifest().activationEvents, ["onStartupFinished"]);
  });

  it("no longer describes itself as a package awaiting its extension layer", () => {
    // The old description said "M2Db-1 populates src/protocol/ only; the VS Code extension layer
    // arrives in M2Db-2". This task is that arrival.
    const { description } = manifest();
    assert.ok(!description.includes("M2Db-2 adds"), description);
    assert.ok(!/arrives in M2Db-2/.test(description), description);
  });
});

describe("the XAVET Activity Bar container", () => {
  it("declares exactly one container, with an icon the package really ships", () => {
    // The four views it holds are declared by Tasks 6-8; this task owns the container alone. An
    // icon is not optional -- VS Code refuses to register a container without one -- so a missing
    // file is a container that silently never appears.
    const containers = manifest().contributes.viewsContainers.activitybar;
    assert.equal(containers.length, 1);

    const container = containers[0];
    assert.ok(container !== undefined);
    assert.equal(container.id, "xavet");
    assert.equal(container.title, "XAVET");

    const icon = path.join(packageRoot(), container.icon);
    assert.ok(fs.existsSync(icon), `the container icon is missing: ${icon}`);
    assert.equal(path.extname(icon), ".svg");
  });
});

describe("what a panel shows when this window registered no provider", () => {
  // The container and its four views are contributed unconditionally, and the providers are not:
  // an untrusted window registers none, by design. Without a `viewsWelcome` the assessor is shown
  // VS Code's generic "no data provider registered" text -- a message about the editor's plumbing
  // in the one window where the extension has something specific to say and cannot say it in a
  // tree. The popup and the output channel carry it too; this is what the panel itself says.

  function welcome(): Array<{ view: string; when: string; contents: string }> {
    const declared = manifest().contributes.viewsWelcome ?? [];
    assert.ok(declared.length > 0, "no viewsWelcome contribution at all");
    return declared;
  }

  it("explains every state in which no provider is registered, in every view", () => {
    // Per *view*, not merely per state. A `viewsWelcome` entry is shown in the one panel it names,
    // and the registrar is all-or-nothing: in a non-`ready` state no provider is registered for any
    // of the four views. Three entries on `xavet.workspace` alone therefore left `xavet.intake`,
    // `xavet.scope` and `xavet.plan` showing VS Code's generic "There is no data provider
    // registered that can provide view data." -- the editor-plumbing sentence this contribution
    // exists to replace -- in exactly the windows it was written for.
    const covered = welcome().map((entry) => `${entry.view} ${entry.when}`);
    const viewIds = Object.values(manifest().contributes.views)
      .flat()
      .map((view) => view.id);
    assert.ok(viewIds.length > 0);

    // Every `WorkbenchState` but `ready`: those are exactly the states the registrar never runs in.
    for (const kind of WORKBENCH_STATE_KINDS.filter((each) => each !== "ready")) {
      for (const viewId of viewIds) {
        assert.ok(
          covered.includes(`${viewId} ${STATE_CONTEXT_KEY} == ${kind}`),
          `no welcome content for ${viewId} in ${kind}: ${JSON.stringify(covered)}`,
        );
      }
    }
  });

  it("says nothing over a view that does have a provider", () => {
    // A welcome shown in the `ready` state would sit on top of the tree it is meant to replace.
    for (const entry of welcome()) {
      assert.ok(!entry.when.includes("== ready"), entry.when);
    }
  });

  it("attaches every entry to a view this manifest really contributes", () => {
    const ids = Object.values(manifest().contributes.views)
      .flat()
      .map((view) => view.id);

    for (const entry of welcome()) {
      assert.ok(ids.includes(entry.view), `${entry.view} is not a contributed view`);
      assert.ok(entry.contents.length > 0, `${entry.view} welcomes with nothing`);
    }
  });
});

describe("how the Extension Host suite is invoked", () => {
  it("is a named script, like its test and test:e2e siblings", () => {
    // No suite in this repository is run by an ad-hoc command line: an invocation that lives only
    // in a CI file is an invocation a developer cannot reproduce.
    const { scripts } = manifest();
    assert.equal(scripts["test:extension"], "node ./out/test/integration/runTest.js");
    assert.equal(scripts["pretest:extension"], "npm run compile");
  });

  it("downloads the host into one anchored, git-ignored location", () => {
    // `@vscode/test-electron`'s default cache path is cwd-relative, and this package is invoked
    // from two different working directories (CI uses `npm --prefix` from the repository root).
    // One explicit path is what makes one ignore entry correct.
    assert.equal(extensionHostCachePath({}), path.join(packageRoot(), ".vscode-test"));

    const ignore = fs.readFileSync(path.join(repositoryRoot(), ".gitignore"), "utf8");
    const entries = ignore.split("\n").map((line) => line.trim());
    assert.ok(
      entries.includes("/clients/vscode/.vscode-test/"),
      "the Extension Host download directory is not git-ignored",
    );
    // `.vscode/` names a directory called exactly `.vscode`; it does not cover `.vscode-test/`,
    // which is why the entry above has to exist on its own.
    assert.ok(entries.includes(".vscode/"), "the unrelated editor-local entry vanished");
  });

  it("lets one variable move that location, for a checkout too deep to start an editor from", () => {
    // VS Code's main process opens a unix domain socket inside its user-data directory, and the
    // path limit for one is about 104 bytes on macOS and Linux alike. A checkout nested deeply
    // enough cannot launch the host at all, so there is one override -- the same shape as the e2e
    // suite's `XAVET_SERVICE` / `XAVET_CLI`, and one knob rather than two because the host's
    // profile lives inside the cache it relocates.
    assert.equal(CACHE_PATH_VARIABLE, "XAVET_VSCODE_TEST_CACHE");
    assert.equal(
      extensionHostCachePath({ [CACHE_PATH_VARIABLE]: "/tmp/xavet-host" }),
      path.resolve("/tmp/xavet-host"),
    );
    // Empty is absent: an exported-but-unset variable must not resolve the cache to the cwd.
    assert.equal(
      extensionHostCachePath({ [CACHE_PATH_VARIABLE]: "" }),
      path.join(packageRoot(), ".vscode-test"),
    );
  });

  it("refuses to open windows on a person's screen, and says what to run instead", async () => {
    const launched: string[] = [];
    const attempt = async (env: NodeJS.ProcessEnv): Promise<void> =>
      launchUnlessRefused(env, async () => void launched.push(JSON.stringify(env)));

    for (const env of [
      {},
      { CI: "" },
      { CI: "false" },
      { CI: "0" },
      { [OPEN_WINDOWS_VARIABLE]: "" },
      { [OPEN_WINDOWS_VARIABLE]: "0" },
    ]) {
      await assert.rejects(attempt(env), (error: Error) => {
        assert.match(error.message, /opens VS Code windows over the work on this screen/);
        assert.ok(error.message.includes(`${OPEN_WINDOWS_VARIABLE}=1`), error.message);
        assert.ok(error.message.includes("npm run test:e2e"), error.message);
        return true;
      });
    }
    assert.deepEqual(launched, [], "a refused run started something");

    // GitHub sets `CI=true`; `1` is what other runners say.
    const allowed = [{ CI: "true" }, { CI: "1" }, { [OPEN_WINDOWS_VARIABLE]: "1" }];
    for (const env of allowed) {
      await attempt(env);
    }
    assert.deepEqual(launched, allowed.map((env) => JSON.stringify(env)));
  });

  it("asks that question before the launcher does anything else", () => {
    // Read from the source, because running the launcher to find out is what must not happen.
    const launcher = withoutComments(
      fs.readFileSync(
        path.join(packageRoot(), "src", "test", "integration", "runTest.ts"),
        "utf8",
      ),
    );
    const afterImports = launcher.slice(launcher.lastIndexOf("\nimport "));
    const topLevelCalls = [...afterImports.matchAll(/^[\w.]+\(.*$/gm)].map((match) => match[0]);

    assert.deepEqual(topLevelCalls, [
      "launchUnlessRefused(process.env, main).catch((error: unknown) => {",
    ]);
    assert.equal([...launcher.matchAll(/\bmain\(/g)].length, 1, "main() is called directly");
  });

  it("keeps the host download and the harness out of any future VSIX", () => {
    // Packaging itself is M2Dc, but the exclusion list is written with the thing it excludes.
    const vscodeignore = fs.readFileSync(path.join(packageRoot(), ".vscodeignore"), "utf8");
    const entries = vscodeignore.split("\n").map((line) => line.trim());
    assert.ok(entries.includes(".vscode-test/**"), ".vscode-test/ may not reach a VSIX");
    assert.ok(entries.includes("out/test/**"), "the compiled test tree may not reach a VSIX");
  });
});

// --------------------------------------------------------------------------
// Design decision 9: no appearance snapshots (M2Db-2, Task 12)
// --------------------------------------------------------------------------

describe("what this package's tests are allowed to pin", () => {
  it("carries no snapshot, screenshot or image-comparison tooling", () => {
    // Design decision 9: "tests pin data, commands, states and reactions -- never pixels". An
    // appearance snapshot is not a syntax a scan can recognise, but the tooling one needs is, and
    // it is how one would have to arrive: Mocha has no snapshot facility of its own, so a pixel
    // comparison or a stored rendering would come into this package as a dependency first.
    const { devDependencies } = manifest();
    const declared = Object.keys(devDependencies);
    assert.deepEqual(
      declared.filter((name) => /snapshot|screenshot|pixelmatch|resemble|image/i.test(name)),
      [],
      "a snapshot or image-comparison package appeared in this manifest",
    );
    // Non-vacuous twice over: the filter read a populated list, and the predicate matches something.
    assert.ok(declared.includes("mocha"), "devDependencies was empty, so the filter judged nothing");
    assert.ok(/snapshot/i.test("jest-snapshot"), "the predicate matches nothing");
  });

  it("commits no snapshot or image artifact anywhere under the package", () => {
    const offenders: string[] = [];
    const walk = (directory: string): void => {
      for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
        // The build output and the Extension Host download are not this package's content and are
        // both git-ignored; `node_modules` is neither, and walking it is minutes not milliseconds.
        if (["node_modules", "out", ".vscode-test"].includes(entry.name)) {
          continue;
        }
        const full = path.join(directory, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (/\.(snap|png|jpg|jpeg|gif|webp|bmp)$/i.test(entry.name)) {
          offenders.push(path.relative(packageRoot(), full));
        }
      }
    };
    walk(packageRoot());

    // `resources/xavet.svg` is the Activity Bar icon the container needs, not an appearance
    // expectation: it is an input to the editor, and no test in this package compares it.
    assert.deepEqual(offenders, [], "an appearance artifact is committed in this package");
  });
});
