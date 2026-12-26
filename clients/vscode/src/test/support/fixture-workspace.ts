/**
 * The real assessment workspace the Extension Host smoke test opens, and the tools that build it.
 *
 * Added by M2Db-2, Task 10. The smoke test's third checkbox is "the workspace view populates
 * from the **real** spawned service", and a real service needs a real workspace to answer about.
 * The folder also has to exist *before* the editor starts, because it is opened as a launch
 * argument, so building it belongs to the launcher (plain Node) rather than to a spec running
 * inside the host.
 *
 * **The workspace is materialized, not committed** -- the same argument
 * `src/test/e2e/service.e2e.test.ts` already makes, and the same four CLI verbs in the same order.
 * A committed workspace would carry content-addressed objects and an audit trail produced by the
 * very code under test: the day either changed, the fixture would describe a workspace this
 * software no longer builds and every assertion over it would still pass. `--detected-at` is pinned
 * so two builds of the same inputs agree byte for byte.
 *
 * That baseline suite keeps its own copy of the sequence rather than calling this one, and the
 * duplication is deliberate: it is one of the three client-side artifacts M2Db-1 named as the
 * frozen protocol contract's conformance evidence
 * (`tools/assessment/tests/test_m2db1_acceptance.py`'s "three artifacts" case). Pointing it at a
 * module a *later* plan added would make the frozen contract's evidence depend on unfrozen
 * scaffolding, which is the one coupling a freeze exists to prevent. Two builds of one documented
 * sequence is the cost; a conformance suite that a later milestone can break is not.
 *
 * **Nothing here is skipped when a tool is missing.** A smoke test that quietly passed on a machine
 * with no service would be worse than no smoke test, so every resolution failure throws with a
 * message naming what to install or which variable to set.
 *
 * **Three environment variables, in the spirit of the e2e suite's `XAVET_SERVICE` / `XAVET_CLI`.**
 * An explicit override always wins over `PATH`, because the reason to set one is that the thing on
 * `PATH` is not the thing you mean:
 *
 * * `XAVET_SERVICE` -- the `xavet-service` script, handed to the extension as `xavet.servicePath`;
 * * `XAVET_CLI` -- the `xavet` script this module builds the fixture with;
 * * `XAVET_PYTHON` -- an interpreter that can run `-m tools...`, used for **both** when the console
 *   scripts are absent or broken. This is the route a source checkout has: the launcher hands the
 *   extension `xavet.pythonPath` and puts the repository root on `PYTHONPATH`, which is exactly the
 *   third branch of `service/resolve.ts`'s own order.
 */

import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { spawnSync } from "node:child_process";

import { findOnPath as shippedFindOnPath } from "../../service/pathLookup";
import {
  ConfigurationValues,
  SERVER_MODULE,
  SERVICE_PATH_SETTING,
  ServiceCommand,
  resolveServiceCommand,
} from "../../service/resolve";
import { repositoryRoot } from "./package-tree";

/** Which half of the smoke test the launched host is running. */
export type SmokePhase = "trusted" | "untrusted";

/** Names the phase the host was launched for; absent means the trusted one. */
export const SMOKE_PHASE_VARIABLE = "XAVET_SMOKE_PHASE";

/** Names the fixture workspace the host was launched against, already resolved. */
export const SMOKE_WORKSPACE_VARIABLE = "XAVET_SMOKE_WORKSPACE";

/** Carries the user-level settings the launcher seeded for the service, as a JSON object. */
export const SMOKE_SEEDED_SETTINGS_VARIABLE = "XAVET_SMOKE_SEEDED_SETTINGS";

/**
 * Which window a spec is running in. Absent means the trusted one, which `runTests()` produces.
 *
 * Read here rather than in each host suite: the two of them declared the same two module-level
 * constants word for word, and the *default* is the load-bearing half -- a spec that read the
 * variable itself and forgot the fallback would silently believe every window was untrusted.
 */
export function smokePhase(env: NodeJS.ProcessEnv = process.env): SmokePhase {
  return env[SMOKE_PHASE_VARIABLE] === "untrusted" ? "untrusted" : "trusted";
}

/** The fixture workspace the launcher built and opened, already absolute and resolved. */
export function smokeWorkspaceRoot(env: NodeJS.ProcessEnv = process.env): string {
  return env[SMOKE_WORKSPACE_VARIABLE] ?? "";
}

/**
 * The user-level `xavet.servicePath` the launcher seeded into this window's profile, or `""`.
 *
 * It depends on the route: `XAVET_SERVICE` and `PATH` seed one, `XAVET_PYTHON` deliberately does
 * not. It comes from the launcher, so a spec can hold the editor's answer against something the
 * editor did not say. The launcher sends the whole seed as JSON, not the bare path, because the
 * editor drops an *empty* variable on the way to the extension host: "none was seeded" would arrive
 * as "nobody said", and only the second one is an error.
 */
export function smokeServicePath(env: NodeJS.ProcessEnv = process.env): string {
  const seeded = env[SMOKE_SEEDED_SETTINGS_VARIABLE];
  if (seeded === undefined) {
    throw new Error(`the launcher set no ${SMOKE_SEEDED_SETTINGS_VARIABLE}`);
  }
  return (JSON.parse(seeded) as ServiceConfiguration["settings"])[SERVICE_PATH_SETTING] ?? "";
}

/** Points at an installed `xavet-service` script. */
const SERVICE_OVERRIDE_VARIABLE = "XAVET_SERVICE";

/** Points at an installed `xavet` script. */
const CLI_OVERRIDE_VARIABLE = "XAVET_CLI";

/** Points at a Python interpreter that can run this repository's modules. */
export const PYTHON_OVERRIDE_VARIABLE = "XAVET_PYTHON";

/**
 * The importable server module, re-exported rather than re-spelled.
 *
 * This file already imports from `service/`, and a second literal here would be a second answer to
 * "which module is the server?" -- the one question the resolver's whole `python-module` branch
 * exists to answer.
 */
export { SERVER_MODULE };

/** The importable CLI module, run with `-m` when only an interpreter is available. */
const CLI_MODULE = "tools.assessment.workbench.cli.main";

/** Who the fixture workspace records as the actor of every operation that built it. */
const FIXTURE_ACTOR = "assessor@example.test";

/** Pinned so two builds of the same inputs produce the same plan, byte for byte. */
const FIXTURE_DETECTED_AT = "2026-07-30T09:00:00Z";

/** Long enough that a slow plan build finishes, short enough that a wedged one fails the run. */
const TOOL_TIMEOUT_MS = 180_000;

/** `plan build` prints whole generated documents; the default 1 MiB pipe buffer is not enough. */
const TOOL_MAX_BUFFER = 64 * 1024 * 1024;

/** A program plus the arguments that always precede the caller's own. */
export interface ToolInvocation {
  readonly command: string;
  readonly args: readonly string[];
  /** What the child needs in its environment -- `PYTHONPATH`, for the source-checkout route. */
  readonly env: Readonly<Record<string, string>>;
}

/** What the launcher must put into the host profile and into the host's environment. */
export interface ServiceConfiguration {
  /** User-level settings seeded into the host profile; `resolve.ts` reads them as `globalValue`. */
  readonly settings: Readonly<Record<string, string>>;
  /** Environment the launched editor -- and so the service child it spawns -- needs. */
  readonly env: Readonly<Record<string, string>>;
  /** Which branch answered, for the launcher's own log. */
  readonly source: "service-override" | "python-override" | "path";
}

/**
 * An executable of that name on `PATH`, or `undefined`.
 *
 * The **shipped** lookup, not a second one. This used to be a private copy with a different rule --
 * it checked `X_OK` where `extension.ts` checked only `isFile()`, and knew nothing about `PATHEXT`
 * -- so the two suites that resolve a service resolved it differently from the extension they were
 * testing, and the extension's own version ran nowhere. `service/pathLookup.ts` is now the one
 * implementation; this wrapper exists only to keep the `env` parameter these callers pass.
 */
export function findOnPath(name: string, env: NodeJS.ProcessEnv = process.env): string | undefined {
  return shippedFindOnPath(name, {
    pathValue: env["PATH"],
    pathExt: env["PATHEXT"],
    platform: process.platform,
    separator: path.delimiter,
  });
}

/** A variable's value when it names an existing file, `undefined` when unset, a throw when wrong. */
function override(variable: string, env: NodeJS.ProcessEnv): string | undefined {
  const value = env[variable];
  if (value === undefined || value.length === 0) {
    return undefined;
  }
  if (!fs.existsSync(value)) {
    throw new Error(`${variable}=${value} names no file`);
  }
  return value;
}

/** The repository root on `PYTHONPATH`, ahead of whatever was already there. */
function pythonPathEnv(env: NodeJS.ProcessEnv): Record<string, string> {
  const existing = env["PYTHONPATH"];
  const root = repositoryRoot();
  return {
    PYTHONPATH: existing === undefined || existing.length === 0 ? root : `${root}${path.delimiter}${existing}`,
  };
}

/**
 * How to run the `xavet` CLI that builds the fixture.
 *
 * The order is the override, then the interpreter, then `PATH` -- an explicit variable outranks
 * `PATH` because the reason to set one is that what is on `PATH` is not what you mean. A checkout
 * whose console scripts cannot import `tools` is exactly that case.
 */
export function resolveCliInvocation(env: NodeJS.ProcessEnv = process.env): ToolInvocation {
  const script = override(CLI_OVERRIDE_VARIABLE, env);
  if (script !== undefined) {
    return { command: script, args: [], env: {} };
  }
  const python = override(PYTHON_OVERRIDE_VARIABLE, env);
  if (python !== undefined) {
    return { command: python, args: ["-m", CLI_MODULE], env: pythonPathEnv(env) };
  }
  const onPath = findOnPath("xavet", env);
  if (onPath !== undefined) {
    return { command: onPath, args: [], env: {} };
  }
  throw new Error(
    "the Extension Host smoke test builds a real assessment workspace and found no `xavet` to " +
      "build it with. Install the distribution (`python -m pip install .` from the repository " +
      `root) so that \`xavet\` is on PATH, or set ${CLI_OVERRIDE_VARIABLE} to the script, or set ` +
      `${PYTHON_OVERRIDE_VARIABLE} to an interpreter that can run \`-m ${CLI_MODULE}\`.`,
  );
}

/**
 * What the extension must be configured with so that it spawns a service that works.
 *
 * This is a *seed for the extension's own resolver*, not a second resolver: every branch below ends
 * in one of the two user-level settings `service/resolve.ts` reads, and the extension still makes
 * the decision. What the launcher owes is that the machine's answer is a working one.
 */
export function resolveServiceConfiguration(env: NodeJS.ProcessEnv = process.env): ServiceConfiguration {
  const script = override(SERVICE_OVERRIDE_VARIABLE, env);
  if (script !== undefined) {
    return { settings: { "xavet.servicePath": script }, env: {}, source: "service-override" };
  }
  const python = override(PYTHON_OVERRIDE_VARIABLE, env);
  if (python !== undefined) {
    // No `xavet.servicePath`, deliberately: leaving it unset is what makes the extension fall
    // through to its third branch, which is the branch this route is testing.
    return { settings: { "xavet.pythonPath": python }, env: pythonPathEnv(env), source: "python-override" };
  }
  const onPath = findOnPath("xavet-service", env);
  if (onPath !== undefined) {
    return { settings: { "xavet.servicePath": onPath }, env: {}, source: "path" };
  }
  throw new Error(
    "the Extension Host smoke test drives the real service and found no `xavet-service` to run. " +
      "Install the distribution (`python -m pip install .` from the repository root) so that " +
      `\`xavet-service\` is on PATH, or set ${SERVICE_OVERRIDE_VARIABLE} to the script, or set ` +
      `${PYTHON_OVERRIDE_VARIABLE} to an interpreter that can run \`-m ${SERVER_MODULE}\`.`,
  );
}

/**
 * The command the shipped resolver answers for `configuration`, for a suite with no editor.
 *
 * Seeded with user-level values, exactly as the launcher seeds the host profile, and never skipped
 * when it fails: a suite that passed on a machine with no service would be worse than no suite.
 */
export function resolveSeededCommand(configuration: ServiceConfiguration): ServiceCommand {
  const resolution = resolveServiceCommand({
    configuration: (section: string): ConfigurationValues => {
      const value = configuration.settings[section];
      return value === undefined ? {} : { globalValue: value };
    },
    lookUpOnPath: (name: string) => findOnPath(name),
  });
  if (resolution.kind !== "resolved") {
    throw new Error(resolution.message);
  }
  return resolution.command;
}

/**
 * Put `values` into this process's environment, and answer how to take them out again.
 *
 * The interpreter route needs `PYTHONPATH` in the service child's environment, which it inherits:
 * the launcher puts it into the editor's, and a suite with no editor puts it into its own.
 */
export function applyEnvironment(values: Readonly<Record<string, string>>): () => void {
  const previous = Object.keys(values).map((name) => [name, process.env[name]] as const);
  Object.assign(process.env, values);
  return (): void => {
    for (const [name, value] of previous) {
      if (value === undefined) {
        delete process.env[name];
      } else {
        process.env[name] = value;
      }
    }
  };
}

/** Run one `xavet` verb, failing loudly with both streams when it does not answer. */
function runCli(cli: ToolInvocation, argv: readonly string[]): void {
  const finished = spawnSync(cli.command, [...cli.args, ...argv], {
    encoding: "utf8",
    timeout: TOOL_TIMEOUT_MS,
    maxBuffer: TOOL_MAX_BUFFER,
    env: { ...process.env, ...cli.env },
  });
  if (finished.error !== undefined) {
    throw new Error(`spawning ${cli.command} failed: ${String(finished.error)}`);
  }
  // 0 is a successful result and 1 a refused one; the fixture sequence expects only successes, and
  // anything else has to surface both streams or the failure is unreadable.
  if (finished.status !== 0) {
    throw new Error(
      `xavet ${argv.join(" ")} exited ${String(finished.status)}\n` +
        `--- stdout ---\n${finished.stdout}\n--- stderr ---\n${finished.stderr}`,
    );
  }
}

/**
 * Build the fixture workspace under a fresh temporary directory and answer its resolved root.
 *
 * `realpathSync` on the temporary parent, not merely `path.resolve`: protocol §3.2 makes an
 * absolute, resolved root the **client's** obligation, and on macOS `os.tmpdir()` is itself the
 * symlink `/var/...`. Handing the launcher an unresolved path would make the smoke test's
 * "already-resolved absolute root" assertion a claim about a link rather than about the contract.
 */
export function buildFixtureWorkspace(cli: ToolInvocation): { root: string; parent: string } {
  const repository = repositoryRoot();
  const fixtures = path.join(repository, "tools", "assessment", "fixtures");
  const contract = path.join(repository, "reference", "epb", "contract");

  const parent = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "xavet-vscode-smoke-")));
  const root = path.join(parent, "workspace");

  runCli(cli, ["workspace", "init", "-w", root, "--actor", FIXTURE_ACTOR, "--format", "json"]);
  runCli(cli, [
    "intake", "import-profile", "-w", root,
    "--profile", path.join(fixtures, "sut-profiles", "incomplete-profile.yaml"),
    "--actor", FIXTURE_ACTOR, "--format", "json",
  ]);
  runCli(cli, [
    "intake", "import-reference", "-w", root,
    "--fact-manifest", path.join(contract, "fact-manifest.yaml"),
    "--rpc", path.join(contract, "reference-project-contract.yaml"),
    "--reference-manifest", path.join(fixtures, "reference-input", "incomplete-profile.manifest.yaml"),
    "--reference-payload", path.join(fixtures, "reference-input", "incomplete-profile.payload.yaml"),
    "--actor", FIXTURE_ACTOR, "--format", "json",
  ]);
  runCli(cli, [
    "plan", "build", "-w", root,
    "--actor", FIXTURE_ACTOR, "--detected-at", FIXTURE_DETECTED_AT, "--format", "json",
  ]);

  return { root, parent };
}

/**
 * Seed one host profile's **user** settings.
 *
 * User settings, not workspace ones, and that is the whole point: `xavet.servicePath` and
 * `xavet.pythonPath` are declared `"scope": "machine"`, so a workspace value would be read, ignored
 * and reported (Task 2) and the smoke test would resolve nothing. Writing them here is what makes
 * the extension's own resolution order end somewhere that works.
 *
 * The trust settings are written for the untrusted profile's benefit: the modal startup prompt
 * would otherwise wait for a human that a headless run does not have. `enabled` stays **true** --
 * turning it off is exactly the vacuity this launcher exists to avoid.
 */
export function seedProfileSettings(
  userDataDir: string,
  settings: Readonly<Record<string, unknown>>,
): void {
  const userDirectory = path.join(userDataDir, "User");
  fs.mkdirSync(userDirectory, { recursive: true });
  fs.writeFileSync(
    path.join(userDirectory, "settings.json"),
    `${JSON.stringify({ ...BASE_PROFILE_SETTINGS, ...settings }, null, 2)}\n`,
    "utf8",
  );
}

/**
 * The executable an assessment workspace *tries* to name, planted in the fixture's own settings.
 *
 * `xavet.servicePath` is declared `"scope": "machine"`, and two review rounds disagreed in writing
 * about what an editor then reports for a workspace that sets it anyway -- one arguing from the
 * window process's sources that `inspect().workspaceValue` carries the attempt, the other that the
 * key is filtered out before anything can see it. Both were readings. Seeding the value into the
 * fixture is what replaces them with an answer: the Extension Host suite asserts what VS Code
 * actually reports, on the one version CI pins, on every run.
 *
 * Deliberately a path that exists nowhere: if the extension ever *did* obey a workspace value, the
 * window could not spawn a service at all and every case in the trusted phase would fail loudly
 * rather than the security property failing quietly.
 */
export const IGNORED_WORKSPACE_SERVICE_PATH = "/nonexistent/xavet-service-chosen-by-the-workspace";

/**
 * An ordinary resource-scoped key seeded beside it, purely as a control.
 *
 * "The workspace's `xavet.servicePath` is not reported to the extension" means nothing unless the
 * same file's *other* keys are: a settings file that was never read would satisfy it just as well.
 * `files.eol` is a built-in setting a workspace is allowed to set, so the Extension Host case can
 * show the file arrived and only the `machine`-scoped key was filtered out of it.
 */
export const WORKSPACE_SETTING_CONTROL = "files.eol";

/** The control's value: not the default (`auto`), so seeing it means the file was applied. */
export const WORKSPACE_SETTING_CONTROL_VALUE = "\n";

/** Write `.vscode/settings.json` into a workspace, as SUT-derived content would already carry it. */
export function seedWorkspaceSettings(
  root: string,
  settings: Readonly<Record<string, unknown>>,
): void {
  const directory = path.join(root, ".vscode");
  fs.mkdirSync(directory, { recursive: true });
  fs.writeFileSync(
    path.join(directory, "settings.json"),
    `${JSON.stringify(settings, null, 2)}\n`,
    "utf8",
  );
}

/** What every launched profile gets, whatever the phase. */
const BASE_PROFILE_SETTINGS: Readonly<Record<string, unknown>> = Object.freeze({
  // Kept enabled on purpose: the untrusted phase is only evidence while workspace trust is a real
  // gate. What is silenced is the *prompt*, which is a modal a headless run cannot answer.
  "security.workspace.trust.enabled": true,
  "security.workspace.trust.startupPrompt": "never",
  "security.workspace.trust.banner": "never",
  "security.workspace.trust.untrustedFiles": "open",
  "window.restoreWindows": "none",
  "extensions.autoCheckUpdates": false,
  "extensions.autoUpdate": false,
  "telemetry.telemetryLevel": "off",
  "update.mode": "none",
  "workbench.startupEditor": "none",
});
