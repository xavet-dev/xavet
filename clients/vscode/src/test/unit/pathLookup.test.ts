/**
 * Finding `xavet-service` on `PATH` -- the second step of Task 2's resolution order.
 *
 * This is the step no test used to reach. It lived beside the `vscode` import in `extension.ts`, so
 * the unit tier could not load it; the Extension Host launcher always seeds a user-level setting,
 * so `resolve.ts` short-circuits before it; and the e2e suite substituted a *second*,
 * differently-implemented copy from `src/test/support/fixture-workspace.ts`. The shipped one
 * accepted a file it could not execute, which is worse than finding nothing: a non-executable
 * `xavet-service` earlier on `PATH` shadows a working one and surfaces one layer later as a spawn
 * failure, where the message can no longer say what happened.
 *
 * Every case below drives the module that ships, over an injected environment and probe, so no
 * assertion here depends on what happens to be installed on the machine running it.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import {
  DEFAULT_WINDOWS_SUFFIXES,
  ExecutableProbe,
  PathEnvironment,
  findOnPath,
  fsProbe,
} from "../../service/pathLookup";

/** A POSIX-shaped environment over the given `PATH` entries. */
function posix(...entries: readonly string[]): PathEnvironment {
  return {
    pathValue: entries.join(":"),
    pathExt: undefined,
    platform: "linux",
    separator: ":",
  };
}

/** A probe that answers from a literal set, and records everything it was asked. */
function probeOver(...executables: readonly string[]): ExecutableProbe & { asked: string[] } {
  const asked: string[] = [];
  return {
    asked,
    isExecutable(candidate: string): boolean {
      asked.push(candidate);
      return executables.includes(candidate);
    },
  };
}

describe("finding an executable on PATH", () => {
  it("answers the first entry that holds one", () => {
    const probe = probeOver("/usr/local/bin/xavet-service", "/usr/bin/xavet-service");

    assert.equal(
      findOnPath("xavet-service", posix("/usr/local/bin", "/usr/bin"), probe),
      "/usr/local/bin/xavet-service",
    );
  });

  it("answers nothing when no entry holds one", () => {
    assert.equal(findOnPath("xavet-service", posix("/usr/bin", "/bin"), probeOver()), undefined);
  });

  it("answers nothing when PATH itself is unset or empty", () => {
    for (const value of [undefined, "", "::"]) {
      const environment = { ...posix(), pathValue: value };
      assert.equal(findOnPath("xavet-service", environment, probeOver("/bin/xavet-service")), undefined);
    }
  });

  it("skips a file it cannot execute rather than shadowing a working one behind it", () => {
    // The defect this module was extracted for. `statSync(...).isFile()` alone accepted a
    // non-executable script sitting earlier on `PATH`; the spawn then failed one layer below the
    // one that could still have explained what to fix.
    const probe = probeOver("/usr/bin/xavet-service");

    const found = findOnPath("xavet-service", posix("/usr/local/bin", "/usr/bin"), probe);

    assert.equal(found, "/usr/bin/xavet-service");
    assert.deepEqual(probe.asked, ["/usr/local/bin/xavet-service", "/usr/bin/xavet-service"]);
  });

  it("never probes a relative PATH entry, which would be judged against the opened folder", () => {
    // `.` and `bin` are resolved against the *current process's* working directory, and an
    // extension host launched as `code .` is sitting in the opened folder -- SUT-derived content.
    // Honouring one would let this module answer with a workspace file and call it "resolved from
    // PATH", the one claim it exists to be able to make truthfully; and `process.ts` pins the
    // child's working directory, so the candidate could not even have been spawned afterwards.
    const probe = probeOver(".", "xavet-service", "bin/xavet-service", "/usr/bin/xavet-service");

    const found = findOnPath("xavet-service", posix(".", "bin", "../tools", "/usr/bin"), probe);

    assert.equal(found, "/usr/bin/xavet-service");
    assert.deepEqual(
      probe.asked,
      ["/usr/bin/xavet-service"],
      "a relative PATH entry was probed against whatever directory this process is sitting in",
    );
  });

  it("answers nothing when every PATH entry is relative", () => {
    // The failure this turns the case above into: the unresolved message, which says what to
    // install or set, rather than a spawn failure one layer below it.
    assert.equal(
      findOnPath("xavet-service", posix(".", "bin"), probeOver("xavet-service", "bin/xavet-service")),
      undefined,
    );
  });

  it("tries no suffixes at all on a POSIX platform", () => {
    const probe = probeOver();

    findOnPath("xavet-service", posix("/usr/bin"), probe);

    assert.deepEqual(probe.asked, ["/usr/bin/xavet-service"]);
  });

  it("tries PATHEXT's suffixes on win32, in the order the machine states them", () => {
    const probe = probeOver("/tools/xavet-service.EXE");
    const environment: PathEnvironment = {
      pathValue: "/tools",
      pathExt: ".COM;.EXE",
      platform: "win32",
      separator: ";",
    };

    assert.equal(findOnPath("xavet-service", environment, probe), "/tools/xavet-service.EXE");
    assert.deepEqual(probe.asked, ["/tools/xavet-service.COM", "/tools/xavet-service.EXE"]);
  });

  it("defaults to suffixes Node can actually spawn when PATHEXT says nothing", () => {
    // `.CMD` and `.BAT` are the two the old default carried, and current Node refuses to spawn
    // either without `shell: true` -- which this lookup deliberately never uses, because a shell is
    // a second place an environment can inject something to run. A branch that can only ever
    // produce a typed spawn error is not a branch worth having.
    assert.equal(DEFAULT_WINDOWS_SUFFIXES, ".EXE;.COM");
    assert.ok(!/\.CMD|\.BAT/i.test(DEFAULT_WINDOWS_SUFFIXES));

    const probe = probeOver();
    findOnPath(
      "xavet-service",
      { pathValue: "/tools", pathExt: undefined, platform: "win32", separator: ";" },
      probe,
    );

    assert.deepEqual(probe.asked, ["/tools/xavet-service.EXE", "/tools/xavet-service.COM"]);
  });
});

describe("the probe that decides whether a candidate can be executed", () => {
  let directory = "";

  before(() => {
    directory = fs.mkdtempSync(path.join(os.tmpdir(), "xavet-path-lookup-"));
  });

  after(() => {
    fs.rmSync(directory, { recursive: true, force: true });
  });

  it("accepts a regular file the process may execute", () => {
    const candidate = path.join(directory, "runnable");
    fs.writeFileSync(candidate, "#!/bin/sh\nexit 0\n", { mode: 0o755 });

    assert.equal(fsProbe.isExecutable(candidate), true);
  });

  it("rejects a file with no execute bit", function () {
    if (process.platform === "win32" || process.getuid?.() === 0) {
      // Windows has no execute bit, and root may execute anything regardless of mode: the claim is
      // not false there, it is unobservable, and skipping says so rather than asserting nothing.
      this.skip();
      return;
    }
    const candidate = path.join(directory, "not-runnable");
    fs.writeFileSync(candidate, "#!/bin/sh\nexit 0\n", { mode: 0o644 });

    assert.equal(fsProbe.isExecutable(candidate), false);
  });

  it("rejects a directory, and anything that is not there at all", () => {
    assert.equal(fsProbe.isExecutable(directory), false);
    assert.equal(fsProbe.isExecutable(path.join(directory, "absent")), false);
  });
});
