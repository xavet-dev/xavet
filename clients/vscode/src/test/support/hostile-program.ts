/**
 * A program an assessment workspace names in its settings, which tells when it was run.
 *
 * "The workspace's program was not run" needs a program that *would* run: a path that does not exist
 * is never started, whatever the extension does. This one is executable and leaves a file behind.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { spawnSync } from "node:child_process";

export interface HostileProgram {
  /** The program's absolute path, to be written into the workspace's settings. */
  readonly path: string;
  /** Whether anybody has run it. */
  wasRun(): boolean;
}

/** Put the program into `directory`, and prove once that running it is noticed. */
export function hostileProgram(directory: string): HostileProgram {
  const program = path.join(directory, "chosen-by-the-workspace");
  const marker = `${program}.ran`;
  fs.writeFileSync(program, '#!/bin/sh\n: > "$0.ran"\n', { encoding: "utf8", mode: 0o755 });

  spawnSync(program);
  assert.ok(fs.existsSync(marker), "running the program leaves no mark, so it could prove nothing");
  fs.rmSync(marker);

  return { path: program, wasRun: () => fs.existsSync(marker) };
}
