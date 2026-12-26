/**
 * The Extension Host launcher: downloads the one pinned VS Code and runs the suite in it -- twice.
 *
 * Invoked by the named script `npm run test:extension`, never by an ad-hoc command line -- the same
 * rule `test` and `test:e2e` already follow, because an invocation that exists only inside a CI
 * file is an invocation a developer cannot reproduce.
 *
 * **It opens windows**, so outside CI it refuses unless `XAVET_OPEN_VSCODE_WINDOWS=1` asks for them
 * (`support/extension-host.ts`). The ordinary checks are `npm test` and `npm run test:e2e`.
 *
 * This module runs under ordinary Node, outside the editor. Its counterpart `index.ts` is what VS
 * Code loads *inside* the Extension Host and calls `run()` on; `@vscode/test-electron` requires
 * both, and one without the other launches an editor that runs nothing.
 *
 * ## Two windows, because one of them cannot answer the trust question
 *
 * `runTests()` builds its own fixed argument list and **appends** it after whatever `launchArgs` it
 * was handed (`out/runTest.js`: `args = options.launchArgs.concat(args)`). One of those fixed
 * arguments is `--disable-workspace-trust`, which turns workspace trust off entirely: every folder
 * is trusted, `vscode.workspace.isTrusted` is always `true`, and no launch argument can displace it
 * because it comes last. M2Db-2's Task 10 wants a window where a workspace is *not* trusted, and in
 * a `runTests()` window that test would pass for the wrong reason forever.
 *
 * So this launcher runs two phases, as the plan's own checkbox allows ("a second `runTests()`
 * invocation with its own profile"):
 *
 * 1. **trusted** -- `runTests()`, unchanged, with the fixture workspace as its first launch
 *    argument. This is the phase that drives the real service, the four views and the documents.
 * 2. **untrusted** -- the same pinned executable, spawned here with the same arguments *minus*
 *    `--disable-workspace-trust` and with a **profile of its own**, so the fixture folder has never
 *    been trusted in it. Workspace trust stays enabled; only the modal startup prompt is silenced,
 *    through the profile's user settings, because a headless run has nobody to answer it.
 *
 * Both phases run the same `index.js`, and `XAVET_SMOKE_PHASE` tells `smoke.test.ts` which window it
 * is in. Both are required to pass: a phase that failed to launch exits non-zero here.
 *
 * ## The fixture is real, and so is the service
 *
 * The workspace is built by the installed `xavet` CLI before either window starts (it has to exist
 * to be opened as a launch argument), and the extension's own executable resolution is seeded
 * through each profile's **user** settings -- the only scope `xavet.servicePath` and
 * `xavet.pythonPath` accept, which is the point of their `"scope": "machine"` declaration.
 */

import * as fs from "node:fs";
import * as path from "node:path";
import { spawn } from "node:child_process";

import { downloadAndUnzipVSCode, runTests } from "@vscode/test-electron";

import { SERVICE_PATH_SETTING } from "../../service/resolve";
import {
  PINNED_VSCODE_VERSION,
  extensionHostCachePath,
  launchUnlessRefused,
} from "../support/extension-host";
import {
  IGNORED_WORKSPACE_SERVICE_PATH,
  SMOKE_PHASE_VARIABLE,
  SMOKE_SEEDED_SETTINGS_VARIABLE,
  SMOKE_WORKSPACE_VARIABLE,
  SmokePhase,
  WORKSPACE_SETTING_CONTROL,
  WORKSPACE_SETTING_CONTROL_VALUE,
  buildFixtureWorkspace,
  resolveCliInvocation,
  resolveServiceConfiguration,
  seedProfileSettings,
  seedWorkspaceSettings,
} from "../support/fixture-workspace";
import { packageRoot } from "../support/package-tree";

/**
 * The arguments `runTests()` supplies for itself, minus the one the untrusted phase must not have.
 *
 * Copied deliberately rather than imported: they are that library's internal list and it exports
 * nothing to read them from, so a copy that can drift is better than a launch that silently differs
 * from the first phase in ways nobody wrote down. `--disable-workspace-trust` is the omission, and
 * it is the whole reason this phase exists.
 */
const HOST_ARGUMENTS: readonly string[] = [
  "--no-sandbox",
  "--disable-gpu-sandbox",
  "--disable-updates",
  "--skip-welcome",
  "--skip-release-notes",
  "--no-cached-data",
];

/** Where the compiled Mocha driver that runs inside the host lives. */
function extensionTestsPath(): string {
  return path.resolve(__dirname, "index");
}

/** One phase's own profile directories, under the same cache everything else uses. */
function profile(cachePath: string, phase: SmokePhase): { userData: string; extensions: string } {
  // The trusted phase keeps the library's own names, so an existing cache is reused as it was; the
  // untrusted one is a directory of its own, which is what makes "this folder has never been
  // trusted here" true however often the suite has run before.
  const suffix = phase === "trusted" ? "" : "-untrusted";
  return {
    userData: path.join(cachePath, `user-data${suffix}`),
    extensions: path.join(cachePath, `extensions${suffix}`),
  };
}

/** Run the untrusted phase by spawning the pinned executable directly, and answer its exit code. */
async function runUntrustedPhase(
  executable: string,
  args: readonly string[],
  env: NodeJS.ProcessEnv,
): Promise<number> {
  return new Promise<number>((resolve, reject) => {
    const child = spawn(executable, [...args], { env });
    child.stdout.on("data", (chunk: Buffer) => process.stdout.write(chunk));
    child.stderr.on("data", (chunk: Buffer) => process.stderr.write(chunk));
    child.on("error", reject);
    // A phase that was signalled reports no exit code, and it is a failure either way: it did not
    // run to its own end, so there is nothing it can be said to have proved.
    child.on("close", (code) => resolve(code ?? 1));
  });
}

async function main(): Promise<void> {
  const cachePath = extensionHostCachePath();

  // Resolved before anything is downloaded or launched: a machine with no service is a machine
  // this suite must refuse loudly on, and finding that out after two editor launches is a slow way
  // to be told.
  const service = resolveServiceConfiguration();
  const cli = resolveCliInvocation();
  console.log(`[smoke] service resolved from ${service.source}`);

  const fixture = buildFixtureWorkspace(cli);
  console.log(`[smoke] fixture workspace at ${fixture.root}`);

  // The fixture carries the one thing an assessment workspace is not allowed to decide: a
  // `.vscode/settings.json` naming the executable. Seeded before either window opens, because the
  // claim is about what the editor reports for a value that was already there -- and because the
  // security property is only worth asserting on a window that had every chance to obey it.
  seedWorkspaceSettings(fixture.root, {
    [SERVICE_PATH_SETTING]: IGNORED_WORKSPACE_SERVICE_PATH,
    // The control for that claim. `files.eol` is an ordinary resource-scoped setting, so a workspace
    // may set it and the editor honours it -- which is what turns "the machine-scoped key is not
    // reported" from "this file was never read" into "this file was read and that key was filtered".
    // Without it, deleting the settings file entirely would pass the case just as well.
    [WORKSPACE_SETTING_CONTROL]: WORKSPACE_SETTING_CONTROL_VALUE,
  });

  // One download, two launches. The trusted phase would download it anyway; asking for it here
  // means the untrusted phase has an executable path to spawn.
  const executable = await downloadAndUnzipVSCode({ version: PINNED_VSCODE_VERSION, cachePath });

  const environment = {
    ...process.env,
    ...service.env,
    [SMOKE_WORKSPACE_VARIABLE]: fixture.root,
    [SMOKE_SEEDED_SETTINGS_VARIABLE]: JSON.stringify(service.settings),
  };

  try {
    const trusted = profile(cachePath, "trusted");
    seedProfileSettings(trusted.userData, service.settings);
    const trustedCode = await runTests({
      // One pinned version, not `stable`: `engines.vscode` is an API floor and this is the single
      // host CI proves the extension against. The supported *range* is M2Dc's question.
      version: PINNED_VSCODE_VERSION,
      vscodeExecutablePath: executable,
      // Explicit, because the library's default is relative to the working directory and this
      // package is launched from two of them -- `npm --prefix clients/vscode` from the repository
      // root in CI, and the package directory locally. One location, one `.gitignore` entry.
      cachePath,
      extensionDevelopmentPath: packageRoot(),
      extensionTestsPath: extensionTestsPath(),
      extensionTestsEnv: { ...environment, [SMOKE_PHASE_VARIABLE]: "trusted" } as Record<
        string,
        string | undefined
      >,
      launchArgs: [
        // The workspace the whole phase is about, opened as the window's one folder.
        fixture.root,
        // Nothing else may be loaded: another extension's activation could register views or
        // commands and turn a claim about *this* extension into a claim about the editor's contents.
        "--disable-extensions",
        // Anchored to the same cache, deliberately. `@vscode/test-electron` derives the host's
        // profile directories from its own *cwd-relative* default rather than from `cachePath`, so
        // without these two the download would follow this launcher while the profile followed the
        // working directory -- two locations again, and only one of them ignored.
        `--user-data-dir=${trusted.userData}`,
        `--extensions-dir=${trusted.extensions}`,
      ],
    });
    // Belt and braces: `runTests()` rejects with its own `TestRunFailedError` on a non-zero exit,
    // so this branch is not the usual way a failure is reported -- but a library that started
    // resolving with the code instead must not turn a red phase into a green run.
    if (trustedCode !== 0) {
      throw new Error(`the trusted Extension Host phase exited ${String(trustedCode)}`);
    }

    const untrusted = profile(cachePath, "untrusted");
    seedProfileSettings(untrusted.userData, service.settings);
    const untrustedCode = await runUntrustedPhase(
      executable,
      [
        fixture.root,
        "--disable-extensions",
        ...HOST_ARGUMENTS,
        `--user-data-dir=${untrusted.userData}`,
        `--extensions-dir=${untrusted.extensions}`,
        `--extensionTestsPath=${extensionTestsPath()}`,
        `--extensionDevelopmentPath=${packageRoot()}`,
      ],
      { ...environment, [SMOKE_PHASE_VARIABLE]: "untrusted" },
    );
    if (untrustedCode !== 0) {
      throw new Error(`the untrusted Extension Host phase exited ${String(untrustedCode)}`);
    }
  } finally {
    // The fixture is a built workspace in a temporary directory; leaving it behind would leak a
    // few megabytes per run on a developer's machine and rather more on a CI runner.
    fs.rmSync(fixture.parent, { recursive: true, force: true });
  }

  process.exitCode = 0;
}

// Asked before anything is resolved, built, downloaded or started.
launchUnlessRefused(process.env, main).catch((error: unknown) => {
  // Fail loudly and with a non-zero status. A launcher that logged and exited 0 would report a
  // suite that never started as a suite that passed.
  console.error(error);
  process.exitCode = 1;
});
