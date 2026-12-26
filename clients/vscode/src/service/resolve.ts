/**
 * Deciding which executable this extension is allowed to spawn (M2Db-2, Task 2).
 *
 * The Assessor Workbench talks to `xavet-service` over stdio, which means something on this machine
 * has to be *executed*. The line is drawn at where that something may be named from: an
 * assessment workspace holds SUT-derived content, so a workspace-controlled executable path is a
 * workspace that can run code on the assessor's machine. The order below therefore consults trusted
 * configuration only, in one direction, with no fourth step that looks at the workspace:
 *
 * 1. the **user-level** `xavet.servicePath`, an explicit choice by the person running the editor;
 * 2. `xavet-service` on `PATH` -- the console script `pyproject.toml` installs with the wheel;
 * 3. the **user-level** `xavet.pythonPath`, run as `-m tools.assessment.workbench.protocol.server`,
 *    for an interpreter whose own environment can already import the distribution but whose `bin/`
 *    the editor's `PATH` does not carry -- a virtual environment the editor was not launched from,
 *    which is the ordinary case for a GUI launch.
 *
 * Branch 3 is *not* a way to run a checkout that was never installed, and it used to be described
 * as one. The child runs in the extension's own installation directory and inherits no `PYTHONPATH`
 * this extension wrote (`process.ts`'s `serviceSpawnEnvironment`), so `-m` can only find `tools`
 * where the interpreter itself can: an install, editable or not. Giving the branch a directory to
 * import from would mean either taking one from the workspace, which must not supply code, or
 * adding a fourth setting whose only job is to put a directory on a security-sensitive `sys.path`
 * for a case `python -m pip install -e .` already answers. So the branch is stated for what it is,
 * in the setting's own description and in {@link nothingResolved}, and `process.ts`'s
 * `exitGuidance` names the fix at the moment an interpreter that cannot import the module exits 1.
 *
 * A *workspace* value for either setting is read and then deliberately discarded. Read, because a
 * workspace `.vscode/settings.json` may carry the key whether or not VS Code applies it, and because
 * the whole point is to be able to say it was there; discarded, because both settings are declared
 * `"scope": "machine"` and a workspace has no business choosing an executable. The discard is
 * returned as a notice rather than swallowed -- a setting that silently does nothing is
 * indistinguishable from a setting that never arrived, and the user is owed the difference.
 *
 * Whether the attempt is *visible* is the editor's decision, not this module's, and it was measured
 * rather than argued: on the pinned host (VS Code 1.134.0) `inspect()` reports neither a
 * `workspaceValue` nor a `workspaceFolderValue` for a `machine`-scoped key, because the
 * configuration model serialized to the extension host carries no raw contents and the MACHINE scope
 * is filtered out of the workspace and folder models before that. The Extension Host suite asserts
 * exactly that against a fixture that really does carry such a file. The reporting branch stays: it
 * is one comparison, the tier below proves what it says, and the guarantee never depended on it --
 * the order below is fed `globalValue` and nothing else, whether or not anything else is visible.
 *
 * **This module imports nothing.** Not `vscode`, whose runtime does not exist in the plain-Node
 * unit tier (`@types/vscode` ships types only), and not `node:fs`, which is how a resolver grows a
 * step that consults the workspace on disk. Its entire input surface is the two ports below, which
 * `extension.ts` constructs from `workspace.getConfiguration(...).inspect(...)` and a `PATH` scan --
 * the first of them through this module's own {@link inspectConfiguration}, which owns the rule
 * that a folder value exists only for a *scoped* inspection, because that rule shipped wrong while
 * it lived in `extension.ts` where nothing could test it.
 * That makes "no workspace file or workspace setting is consulted" a property of the module, not a
 * habit of its call sites, and `resolve.test.ts` asserts it with a source scan.
 *
 * **Naming the executable is not the whole of the guarantee, and this module owns only the naming.**
 * A child spawned with an inherited working directory takes that directory from the extension host,
 * which is the *opened folder* whenever the editor was launched as `code .` -- and `python -m` puts
 * it on `sys.path` ahead of `PYTHONPATH`, so a `tools/assessment/workbench/protocol/server.py`
 * inside an assessment workspace would run in place of the real module. Refusing to let a workspace
 * *name* the program would then have bought nothing, because the workspace supplied the code. The
 * other half is `process.ts`'s `SERVICE_WORKING_DIRECTORY`: every spawn runs in the extension's own
 * installation directory, whatever this module resolved.
 *
 * Nothing here checks that the resolved command *exists* or is executable: that would need a
 * filesystem, and it would answer a question the spawn is about to answer authoritatively anyway.
 * A named-but-missing executable is Task 3's typed spawn failure.
 */

/** The user-level setting naming the `xavet-service` executable outright. */
export const SERVICE_PATH_SETTING = "xavet.servicePath";

/** The user-level setting naming a Python interpreter that can import the server module. */
export const PYTHON_PATH_SETTING = "xavet.pythonPath";

/** The console script `pyproject.toml` installs; the name looked up on `PATH`. */
export const SERVICE_EXECUTABLE_NAME = "xavet-service";

/** The importable server module, run with `-m` when only an interpreter is configured. */
export const SERVER_MODULE = "tools.assessment.workbench.protocol.server";

/**
 * What one setting looks like to the resolver.
 *
 * The shape mirrors `WorkspaceConfiguration.inspect()`, which is the only VS Code API that keeps a
 * user value and a workspace value apart. Every other accessor returns the *effective* value, and
 * an effective value cannot answer "did the workspace try?".
 */
export interface ConfigurationValues {
  /** The value set in user (global) settings, if any. */
  readonly globalValue?: string;
  /** The value the *workspace* carries -- never used, always reported. */
  readonly workspaceValue?: string;
  /**
   * The distinct values the *folders* of a multi-root window carry -- never used, always reported.
   *
   * `inspect()` reports a folder value separately from `workspaceValue`, and a folder-scoped
   * attempt is the same attempt: a folder of an assessment workspace is exactly the SUT-derived
   * content that must not name an executable. Reported for the same reason -- a setting
   * that silently does nothing is indistinguishable from one that never arrived.
   *
   * A *list*, because a multi-root window has one value per folder and reporting the first one
   * found would leave every other folder's attempt exactly as silent as carrying none of them did.
   * {@link inspectConfiguration} is what collects them; a reader that asks the editor for one
   * unscoped `inspect()` can never populate this, which is a defect this port cannot express.
   */
  readonly workspaceFolderValues?: readonly string[];
}

/**
 * One setting as the editor reports it for one scope; the shape of `inspect()`'s answer.
 *
 * Structural on purpose: `WorkspaceConfiguration.inspect<string>()` returns an object with these
 * three among its keys, so `extension.ts` hands its result over without translating it.
 */
export interface InspectedSetting {
  readonly globalValue?: string;
  readonly workspaceValue?: string;
  readonly workspaceFolderValue?: string;
}

/**
 * How {@link inspectConfiguration} reaches the editor's configuration, and nothing else.
 *
 * `Scope` is whatever a folder is to the caller -- `vscode.Uri` in `extension.ts`, a string in the
 * tests. This module never looks inside one; it only hands it back.
 */
export interface ConfigurationInspection<Scope> {
  /**
   * The window's workspace folders, in the editor's order.
   *
   * One entry in a single-folder window and none only when the window has no folder open at all --
   * `vscode.workspace.workspaceFolders` is `undefined` there, which `extension.ts` reads as `[]`.
   * The folder loop below is therefore *made* pointless by a single-folder window rather than
   * skipped by one: where the editor reports a folder value at all it does so only for a
   * folder-scoped read, and the duplicate a single folder would produce -- the same file reported as
   * both the workspace value and the folder value -- is what {@link resolveServiceCommand}'s
   * equality guard exists for. (For these two `machine`-scoped settings the pinned host reports
   * neither; see the module comment.)
   */
  readonly folders: readonly Scope[];
  /** `getConfiguration(namespace, scope).inspect<string>(key)`, scope omitted for the window. */
  inspect(namespace: string, key: string, scope?: Scope): InspectedSetting | undefined;
}

/**
 * Read one setting into a {@link ConfigurationValues}, folder scopes included.
 *
 * **The folder loop is the whole reason this function exists.** VS Code populates
 * `inspect().workspaceFolderValue` **only** when the configuration was obtained *for a resource*:
 * `getConfiguration(namespace).inspect(key)` leaves it `undefined` in every window, multi-root
 * ones included. A reader that inspects once, unscoped, therefore reports no folder-scoped attempt
 * ever -- which is the silence the notice exists to remove, dressed up as a feature that works.
 * Asking once per folder is what makes the report reachable in the only window where the scope
 * exists.
 *
 * Pure, and in this module rather than in `extension.ts`, so the rule above is testable without a
 * running editor -- which is exactly how it came to be wrong.
 */
export function inspectConfiguration<Scope>(
  section: string,
  ports: ConfigurationInspection<Scope>,
): ConfigurationValues {
  const lastDot = section.lastIndexOf(".");
  const namespace = section.slice(0, lastDot);
  const key = section.slice(lastDot + 1);

  // The window-level read: `globalValue` and `workspaceValue` are the same whichever resource they
  // are asked for, and this is the only read a window with no folder at all can make.
  const windowValues = ports.inspect(namespace, key);
  const folderValues: string[] = [];
  for (const folder of ports.folders) {
    const perFolder = ports.inspect(namespace, key, folder)?.workspaceFolderValue;
    // Distinct rather than one per folder: two folders of the same workspace carrying the same
    // path is one attempt to report, and the sentence would be identical twice.
    if (perFolder !== undefined && !folderValues.includes(perFolder)) {
      folderValues.push(perFolder);
    }
  }

  // Built by assignment rather than as a literal: `exactOptionalPropertyTypes` distinguishes "the
  // property is absent" from "the property is present and undefined", and this port's contract is
  // the former.
  const values: {
    globalValue?: string;
    workspaceValue?: string;
    workspaceFolderValues?: readonly string[];
  } = {};
  if (windowValues?.globalValue !== undefined) {
    values.globalValue = windowValues.globalValue;
  }
  if (windowValues?.workspaceValue !== undefined) {
    values.workspaceValue = windowValues.workspaceValue;
  }
  if (folderValues.length > 0) {
    values.workspaceFolderValues = folderValues;
  }
  return values;
}

/**
 * Whether a configuration change is one this resolver would answer differently for.
 *
 * The predicate is `vscode.ConfigurationChangeEvent.affectsConfiguration` in `extension.ts` and a
 * plain function in the tests. It lives here rather than at the call site because *which* settings
 * decide the executable is this module's knowledge: a fourth source added below would otherwise
 * have to be remembered in a listener nothing can test.
 *
 * The recovery every unresolved window prescribes -- "set `xavet.servicePath` in your user
 * settings" -- is only true if something re-runs resolution when they do. This is what a window
 * subscribes to so that it is.
 */
export function affectsServiceResolution(affects: (section: string) => boolean): boolean {
  return affects(SERVICE_PATH_SETTING) || affects(PYTHON_PATH_SETTING);
}

/** Reads one setting by its full section name (`xavet.servicePath`). */
export type ConfigurationReader = (section: string) => ConfigurationValues;

/** Finds an executable by name on `PATH`, or answers `undefined`. No VS Code API is involved. */
export type PathLookup = (name: string) => string | undefined;

/** The ports the resolver runs over, and its complete input surface. */
export interface ResolutionPorts {
  readonly configuration: ConfigurationReader;
  readonly lookUpOnPath: PathLookup;
}

/** Which of the three trusted sources produced the command, for diagnostics and for tests. */
export type ResolutionSource = "user-setting" | "path" | "python-module";

/** A spawnable command: the program, its arguments, and where the decision came from. */
export interface ServiceCommand {
  readonly command: string;
  readonly args: readonly string[];
  readonly source: ResolutionSource;
}

/**
 * Something the user should be told, independently of whether resolution succeeded.
 *
 * Shaped for the `Notifier` port (`(level, message) => void`) that `extension.ts` owns. The
 * resolver does not hold that port -- it is a pure function and returns what it would have said,
 * which is also what makes the saying testable.
 */
export interface ResolutionNotice {
  readonly level: "warning";
  readonly message: string;
}

/** Resolution succeeded: here is the command, plus anything worth reporting on the way. */
export interface ResolvedService {
  readonly kind: "resolved";
  readonly command: ServiceCommand;
  readonly notices: readonly ResolutionNotice[];
}

/** Resolution failed: here is an actionable message, plus anything worth reporting. */
export interface UnresolvedService {
  readonly kind: "unresolved";
  readonly message: string;
  readonly notices: readonly ResolutionNotice[];
}

/** The resolver's answer. It always answers; it never throws. */
export type ServiceResolution = ResolvedService | UnresolvedService;

/**
 * Whether two resolutions would run the same thing, notices aside.
 *
 * {@link affectsServiceResolution} answers "is this a setting the resolver reads?", which is
 * scope-blind: `ConfigurationChangeEvent.affectsConfiguration` fires for a `machine`-scoped value
 * written by the *workspace* exactly as it does for a user-level one. Those are the values this
 * module reads and then deliberately discards, so resolution provably answers the same thing -- and
 * rebuilding a window over them would let an assessment workspace, which is SUT-derived, drive the
 * editor into a teardown-and-respawn cycle by writing `.vscode/settings.json`: every in-flight read
 * failed, every open artifact document stale, every service child killed and started again, for a
 * change that could not have altered any of them.
 *
 * The notices are *not* part of the comparison: a workspace value that has just appeared is worth
 * saying, and worth saying once, which is the notice router's job rather than a reason to restart
 * every service process in the window.
 */
export function sameServiceResolution(
  previous: ServiceResolution | null,
  next: ServiceResolution,
): boolean {
  if (previous === null) {
    return false;
  }
  if (next.kind === "unresolved") {
    // The message is the whole of what an unresolved window shows, so two failures that say the
    // same sentence are the same failure.
    return previous.kind === "unresolved" && previous.message === next.message;
  }
  if (previous.kind !== "resolved") {
    return false;
  }
  const before = previous.command;
  const after = next.command;
  // `source` too, and not only the program: which of the three branches answered is part of what
  // the window reports about itself.
  return (
    before.command === after.command &&
    before.source === after.source &&
    before.args.length === after.args.length &&
    before.args.every((argument, index) => argument === after.args[index])
  );
}

/**
 * A configured value, or `undefined` when there is nothing usable there.
 *
 * An empty string is *absent*, not an executable named nothing: VS Code writes `""` for a string
 * setting the user opened and left alone, and spawning it would fail one layer below the one that
 * could still explain what went wrong.
 */
function present(value: string | undefined): string | undefined {
  return value !== undefined && value.length > 0 ? value : undefined;
}

/** The warning a workspace-supplied value earns. `where` names which of the two carried it. */
function ignoredWorkspaceValue(setting: string, value: string, where: string): ResolutionNotice {
  return {
    level: "warning",
    message:
      `This ${where} sets ${setting} to ${JSON.stringify(value)}. It is ignored: an assessment ` +
      "workspace holds content derived from the system under assessment and may not choose the " +
      `executable the Workbench runs. Set ${setting} in your user settings if you meant it.`,
  };
}

/** The message shown when none of the three trusted sources named anything. */
function nothingResolved(): string {
  return (
    `No XAVET service executable could be found. Install the distribution so that ` +
    `${SERVICE_EXECUTABLE_NAME} is on your PATH (\`python -m pip install .\` from the repository ` +
    `root), or set ${SERVICE_PATH_SETTING} in your user settings to the ${SERVICE_EXECUTABLE_NAME} ` +
    `script, or set ${PYTHON_PATH_SETTING} to a Python interpreter that already has the ` +
    `distribution installed, so that \`-m ${SERVER_MODULE}\` runs -- the Workbench adds nothing ` +
    "to PYTHONPATH and runs the service outside every workspace, so an interpreter pointed at a " +
    "checkout that was never installed is not enough. Both settings are user-level: a value set " +
    "by this workspace is deliberately ignored. Setting either one takes effect at once -- the " +
    "window resolves again and reopens its Workbench; an installation onto PATH takes effect when " +
    "the window is reloaded."
  );
}

/**
 * Resolve the service command from trusted configuration only.
 *
 * Both settings are inspected up front, so an ignored workspace value is reported whichever branch
 * of the order ends up winning -- the workspace attempted to choose an executable, and that is
 * worth saying even when the attempt changed nothing.
 */
export function resolveServiceCommand(ports: ResolutionPorts): ServiceResolution {
  const servicePath = ports.configuration(SERVICE_PATH_SETTING);
  const pythonPath = ports.configuration(PYTHON_PATH_SETTING);

  const notices: ResolutionNotice[] = [];
  for (const [setting, values] of [
    [SERVICE_PATH_SETTING, servicePath],
    [PYTHON_PATH_SETTING, pythonPath],
  ] as const) {
    const attempted = present(values.workspaceValue);
    if (attempted !== undefined) {
      notices.push(ignoredWorkspaceValue(setting, attempted, "workspace"));
    }
    // Reported separately from the workspace value, because it is a separate place somebody wrote
    // it and the sentence has to send them to the right file; and once per distinct value, because
    // a multi-root window can carry a different one in each folder and reporting one of them would
    // leave the rest exactly as silent as reporting none.
    for (const value of values.workspaceFolderValues ?? []) {
      const perFolder = present(value);
      if (perFolder !== undefined && perFolder !== attempted) {
        notices.push(ignoredWorkspaceValue(setting, perFolder, "workspace folder"));
      }
    }
  }

  const command = firstTrustedCommand(
    present(servicePath.globalValue),
    present(pythonPath.globalValue),
    ports,
  );
  return command === undefined
    ? { kind: "unresolved", message: nothingResolved(), notices }
    : { kind: "resolved", command, notices };
}

/** The order itself, with the workspace values already discarded by the caller. */
function firstTrustedCommand(
  configuredService: string | undefined,
  configuredPython: string | undefined,
  ports: ResolutionPorts,
): ServiceCommand | undefined {
  if (configuredService !== undefined) {
    return { command: configuredService, args: [], source: "user-setting" };
  }

  const onPath = present(ports.lookUpOnPath(SERVICE_EXECUTABLE_NAME));
  if (onPath !== undefined) {
    return { command: onPath, args: [], source: "path" };
  }

  if (configuredPython !== undefined) {
    return { command: configuredPython, args: ["-m", SERVER_MODULE], source: "python-module" };
  }

  return undefined;
}
