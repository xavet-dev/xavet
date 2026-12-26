/**
 * Finding an executable by name on `PATH` (M2Db-2, Task 2's second resolution step).
 *
 * A module of its own rather than a helper inside `extension.ts`, for one reason: the version that
 * *ships* has to be the version that is *tested*. While this lived beside the `vscode` import no
 * unit test could load it, the Extension Host launcher always seeds a setting so the resolver never
 * reached it, and the e2e suite compensated with a second, differently-implemented copy in
 * `src/test/support/fixture-workspace.ts` -- two implementations of one rule, neither of them
 * exercised where it mattered.
 *
 * Three decisions, two of which were wrong in the copy that shipped first.
 *
 * **Executable, not merely present.** A file called `xavet-service` that nobody may execute is not
 * a resolution: it shadows a working one further down `PATH` and surfaces one layer later as a
 * spawn failure, where the message can no longer say what happened. `X_OK` is the same check the
 * shell makes.
 *
 * **Only suffixes that can actually be spawned.** On Windows the candidate suffixes come from
 * `PATHEXT`, and the default here is `.EXE;.COM` rather than the system's fuller list: current Node
 * refuses to `spawn` a `.CMD` or `.BAT` without `shell: true`, and this lookup deliberately never
 * goes through a shell -- a shell is a second place an environment can inject something to run. A
 * resolution branch that can only ever produce a typed spawn error is not a branch worth having.
 *
 * **Absolute entries only.** A relative `PATH` entry is resolved against the *current process's*
 * working directory, and an extension host launched as `code .` is sitting in the opened folder --
 * SUT-derived content. Honouring one would let this module report a workspace file as
 * "resolved from PATH", which is precisely the claim it exists to make truthfully; and because
 * `process.ts` pins the child's working directory, such a candidate could not even be spawned
 * afterwards. Skipping it turns a spawn failure with no explanation into the unresolved message,
 * which has one.
 *
 * Pure over `process.env` and `node:fs`; no `vscode`, and no shell.
 */

import * as fs from "node:fs";
import * as path from "node:path";

/** The suffixes tried on Windows when `PATHEXT` says nothing. Both are directly spawnable. */
export const DEFAULT_WINDOWS_SUFFIXES = ".EXE;.COM";

/** As much of `node:fs` as the lookup needs, injected so a test can answer without a filesystem. */
export interface ExecutableProbe {
  /** Whether `candidate` is a file the current process may execute. Never throws. */
  isExecutable(candidate: string): boolean;
}

/** The real probe: a regular file the process may execute, exactly as a shell would judge it. */
export const fsProbe: ExecutableProbe = {
  isExecutable(candidate: string): boolean {
    try {
      if (!fs.statSync(candidate).isFile()) {
        return false;
      }
      fs.accessSync(candidate, fs.constants.X_OK);
      return true;
    } catch {
      // Not there, not a file, or not executable. The next candidate is the answer, or there is none.
      return false;
    }
  },
};

/** What a lookup reads about the machine it is running on. */
export interface PathEnvironment {
  readonly pathValue: string | undefined;
  readonly pathExt: string | undefined;
  readonly platform: string;
  readonly separator: string;
}

/** The current process's own environment, which is what `extension.ts` passes. */
export function currentPathEnvironment(): PathEnvironment {
  return {
    pathValue: process.env["PATH"],
    pathExt: process.env["PATHEXT"],
    platform: process.platform,
    separator: path.delimiter,
  };
}

/** The first entry of `PATH` holding an executable called `name`, or `undefined`. */
export function findOnPath(
  name: string,
  environment: PathEnvironment = currentPathEnvironment(),
  probe: ExecutableProbe = fsProbe,
): string | undefined {
  const entries = (environment.pathValue ?? "")
    .split(environment.separator)
    // Absolute entries only. A relative `PATH` entry -- `.`, or `bin` -- is joined against the
    // *process's* working directory, which for an extension host launched as `code .` is the opened
    // folder: an assessment workspace holding SUT-derived content. Probing there would let a
    // workspace file be reported by this resolver as "resolved from PATH", which is the one claim
    // it exists to be able to make truthfully, and the spawn would then run somewhere else entirely
    // (`process.ts` pins the child's cwd) and fail with ENOENT one layer below the message that
    // could still have explained it. An empty entry is the same case spelled shorter.
    .filter((entry) => entry !== "" && path.isAbsolute(entry));
  const suffixes =
    environment.platform === "win32"
      ? (environment.pathExt ?? DEFAULT_WINDOWS_SUFFIXES).split(";").filter((each) => each !== "")
      : [""];
  for (const entry of entries) {
    for (const suffix of suffixes) {
      const candidate = path.join(entry, name + suffix);
      if (probe.isExecutable(candidate)) {
        return candidate;
      }
    }
  }
  return undefined;
}
