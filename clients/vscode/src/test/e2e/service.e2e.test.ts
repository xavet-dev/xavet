/**
 * The headless end-to-end smoke test.
 *
 * Every other suite in this package drives the client against bytes -- committed fixtures, or a
 * transport a test wrote. This one drives it against the **installed `xavet-service` process**, over
 * real pipes, and that difference is the whole evidence the v1 freeze rests on: a contract exercised
 * only by fixtures is a contract two implementations agreed to read the same way, not one they
 * agreed to *speak* the same way.
 *
 * Four properties, one per checkbox of the task, and each is a thing no in-process suite can show:
 *
 * * **The five read-only methods answer over a spawned process.** The client is handed the child's
 *   stdout and nothing else; the capability list it checks against is the one the real dispatcher
 *   advertised, not a fixture's copy of it.
 * * **Structural parity with the CLI.** For each method, `response.result` deep-equals
 *   `JSON.parse(<the corresponding \`xavet ... --format json\` stdout>)`. *Structural*, never
 *   byte-wise: the CLI prints indented, key-sorted JSON and the protocol carries compact JSON inside
 *   an envelope, so byte equality would be a claim about two renderers rather than about the one
 *   `Result` underneath both. This is the M2Da parity contract
 *   (`docs/assessor-workbench-cli.md` §4.2) asserted across the language boundary.
 * * **Clean shutdown.** Closing stdin ends the process with exit code 0 and no signal, unaided --
 *   nothing here kills the child, so a server that needed killing fails by timing out rather than by
 *   passing quietly.
 * * **Stderr never corrupts the frame stream.** An exception that is not a `WorkbenchError` is what
 *   the contract calls `internal-error`: a multi-line traceback goes to stderr *while the session is
 *   open*, the client is owed exactly one sanitized error frame for it, and the next request must
 *   still be served. No input is known to raise one, and one that did would be a defect to repair
 *   rather than to build on, so the fault is put in from outside ({@link FAULT_MODULE}). The process,
 *   its traceback and its pipes are real: a dispatcher called in process could not show that the two
 *   streams stayed separate through the operating system's pipes.
 *
 * **The fixture workspace is materialized, not committed.** It is built here by the installed
 * `xavet` CLI from inputs this repository already tracks (`tools/assessment/fixtures/sut-profiles/`,
 * `tools/assessment/fixtures/reference-input/`, `reference/epb/contract/`), in the materialized
 * mode ("The two intake modes" in `docs/assessor-workbench-cli.md`). Committing a built workspace
 * would commit content-addressed objects and an audit trail whose producer is the code under test:
 * the moment either changed, the fixture would be describing a workspace this software no longer
 * builds, and every parity assertion would still pass. `--detected-at` is pinned, so two builds of
 * the same inputs are byte-identical.
 *
 * **Both executables are resolved on `PATH`**, or named outright through `XAVET_SERVICE` /
 * `XAVET_CLI`. Nothing is skipped when they are missing -- a smoke test that quietly passed on an
 * environment with no server would be worse than no smoke test. See `clients/vscode/README.md` for
 * the install this suite expects.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { ChildProcessWithoutNullStreams, spawn, spawnSync } from "node:child_process";

import {
  FrameTransport,
  PROTOCOL_TOKEN,
  ProtocolClient,
  ProtocolError,
  UncorrelatedFault,
} from "../../protocol/client";
import { JsonObject } from "../../protocol/framing";
import { repositoryRoot } from "../support/package-tree";

/** The five read-only methods of v1.0, and the CLI verb each one must agree with. */
const PARITY: ReadonlyArray<{ readonly method: string; readonly verb: readonly string[] }> = [
  { method: "workspace.show", verb: ["workspace", "show"] },
  { method: "workspace.validate", verb: ["workspace", "validate"] },
  { method: "intake.show", verb: ["intake", "show"] },
  { method: "scope.show", verb: ["scope", "show"] },
  // `plan review` without `--actor`/`--confirm` is the CLI's read-only view; `plan.show` is the
  // protocol's unambiguous name for exactly that call (`plan_service.get_plan_review_view`).
  { method: "plan.show", verb: ["plan", "review"] },
];

/** Who the fixture workspace records as the actor of every operation that built it. */
const ACTOR = "assessor@example.test";

/** Pinned so two builds of the same inputs produce the same plan, byte for byte. */
const DETECTED_AT = "2026-07-30T09:00:00Z";

/** What the injected exception says. It belongs on stderr, and nowhere on the wire. */
const FAULT_TEXT = "a fault put in by the end-to-end suite";

/**
 * A `sitecustomize` module, which Python imports at start-up from a directory on `PYTHONPATH`.
 *
 * It makes the service function behind `workspace.show` raise in the one child that is started with
 * it. The program has no part in this: the dispatcher looks every service function up in its module
 * when it is called. An interpreter that did not import the module would answer `workspace.show`
 * normally, and the test would fail on the missing rejection.
 */
const FAULT_MODULE = `
from tools.assessment.workbench import workspace


def open_workspace(root):
    raise ValueError(${JSON.stringify(FAULT_TEXT)})


workspace.open_workspace = open_workspace
`;

/** Long enough that a stalled child fails instead of hanging CI, short enough to still be watched. */
const PROCESS_TIMEOUT_MS = 60_000;

/** `plan.show` carries whole generated documents; the default 1 MiB pipe buffer is not enough. */
const CLI_MAX_BUFFER = 64 * 1024 * 1024;

/**
 * One executable, resolved the way a process manager would resolve it.
 *
 * Throws rather than skipping: this is the only suite in the repository that can fail when the
 * contract's two implementations disagree over a real process boundary, and a silent skip would
 * turn that into a green run on a machine where nothing was tested.
 */
function resolveExecutable(name: string, overrideVariable: string): string {
  const override = process.env[overrideVariable];
  if (override !== undefined && override.length > 0) {
    if (!fs.existsSync(override)) {
      throw new Error(`${overrideVariable}=${override} names no file`);
    }
    return override;
  }
  for (const directory of (process.env["PATH"] ?? "").split(path.delimiter)) {
    if (directory.length === 0) {
      continue;
    }
    const candidate = path.join(directory, name);
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      return candidate;
    } catch {
      // Not here; keep looking. An unreadable PATH entry is not this test's problem to report.
    }
  }
  throw new Error(
    `no executable ${JSON.stringify(name)} on PATH and no ${overrideVariable} override. This suite ` +
      "drives the *installed* distribution: install the wheel (`python -m pip install .`) into an " +
      "environment whose scripts are on PATH, or point the override at the script directly. See " +
      "clients/vscode/README.md.",
  );
}

/** Run one `xavet` verb and return its `--format json` stdout. */
function runCli(cli: string, argv: readonly string[]): string {
  const finished = spawnSync(cli, [...argv], {
    encoding: "utf8",
    timeout: PROCESS_TIMEOUT_MS,
    maxBuffer: CLI_MAX_BUFFER,
  });
  assert.equal(finished.error, undefined, `spawning ${cli} failed: ${String(finished.error)}`);
  // 0 is a successful result and 1 is a *refused* one -- both are legitimate answers about the
  // assessment and both print a whole `Result`. 2 and 3 are usage and internal faults, which are
  // this suite's own bug and must never be read as a payload.
  assert.ok(
    finished.status === 0 || finished.status === 1,
    `xavet ${argv.join(" ")} exited ${String(finished.status)}\n` +
      `--- stdout ---\n${finished.stdout}\n--- stderr ---\n${finished.stderr}`,
  );
  return finished.stdout;
}

/**
 * The `xavet-service` process, with this package's own client wired to its pipes.
 *
 * The raw stdout bytes are kept alongside the decoded frames, because "the client understood the
 * session" and "stdout carried nothing but frames" are different claims and only the second one
 * catches a stray `print` in a service.
 */
class ServiceProcess {
  readonly client: ProtocolClient;
  readonly uncorrelated: UncorrelatedFault[] = [];

  private readonly child: ChildProcessWithoutNullStreams;
  private readonly stdoutChunks: Buffer[] = [];
  private readonly stderrChunks: Buffer[] = [];
  private readonly finished: Promise<{ code: number | null; signal: NodeJS.Signals | null }>;
  private killed = false;
  private readonly stdinErrors: Error[] = [];

  constructor(command: string, env: NodeJS.ProcessEnv = process.env) {
    this.child = spawn(command, [], { env });

    // A write to the stdin of a process that has already exited raises `EPIPE` as an `'error'`
    // event, and an unhandled `'error'` on a stream takes the whole mocha process down. That would
    // report a server that died mid-session as a crashed runner rather than as the assertion that
    // was watching for it -- which is precisely the failure this suite exists to diagnose. Recorded
    // here and asserted on by the cases that claim a clean shutdown.
    this.child.stdin.on("error", (cause: Error): void => {
      this.stdinErrors.push(cause);
    });

    const transport: FrameTransport = {
      send: (frame: Uint8Array): void => {
        this.child.stdin.write(Buffer.from(frame));
      },
    };
    this.client = new ProtocolClient(transport, {
      // The client's own diagnostics are captured rather than printed: a passing run should be
      // quiet, and a failing one reports the faults through the assertion that noticed them.
      log: (): void => {},
      onUncorrelated: (fault: UncorrelatedFault): void => {
        this.uncorrelated.push(fault);
      },
    });

    this.child.stdout.on("data", (chunk: Buffer): void => {
      this.stdoutChunks.push(chunk);
      this.client.receive(chunk);
    });
    this.child.stderr.on("data", (chunk: Buffer): void => {
      this.stderrChunks.push(chunk);
    });

    this.finished = new Promise((resolve, reject) => {
      this.child.on("error", reject);
      this.child.on("close", (code, signal) => {
        this.client.end();
        resolve({ code, signal });
      });
    });
  }

  /** Every byte the child put on stdout so far. */
  get stdout(): Buffer {
    return Buffer.concat(this.stdoutChunks);
  }

  /** Everything the child logged, decoded as the UTF-8 text it is. */
  get stderr(): string {
    return Buffer.concat(this.stderrChunks).toString("utf8");
  }

  /**
   * Write bytes to the child *past* the client.
   *
   * The only way to put something on the wire the client would never produce -- an unterminated
   * tail, in the one case that needs it. Everything else goes through `client`, because a suite that
   * hand-wrote its requests would be testing its own idea of the contract.
   */
  writeRaw(bytes: Uint8Array): void {
    this.child.stdin.write(Buffer.from(bytes));
  }

  /** Close stdin -- the contract's own shutdown -- and wait for the process to end. */
  async close(): Promise<{ code: number | null; signal: NodeJS.Signals | null }> {
    this.child.stdin.end();
    return this.finished;
  }

  /** Whether anything in this test ever had to kill the child. Clean shutdown asserts it did not. */
  get wasKilled(): boolean {
    return this.killed;
  }

  /**
   * Every error the child's stdin reported -- `EPIPE` being the one that matters.
   *
   * A non-empty list means a frame was written to a process that was no longer reading, so the
   * request it carried was never answered. Asserted empty wherever the case claims a session ran to
   * its own end.
   */
  get stdinFaults(): readonly Error[] {
    return this.stdinErrors;
  }

  /** Last resort for a failing case, so one stuck child cannot outlive the run. */
  async dispose(): Promise<void> {
    if (this.child.exitCode === null && this.child.signalCode === null) {
      this.killed = true;
      this.child.kill("SIGKILL");
    }
    await this.finished.catch(() => undefined);
  }
}

/**
 * Every LF-terminated line on stdout, insisting each one really is a frame.
 *
 * The trailing-LF check is the one that catches a truncated final frame: splitting alone would hand
 * back a half-written object as though it were a line.
 */
function decodedFrames(raw: Buffer): JsonObject[] {
  if (raw.length === 0) {
    return [];
  }
  assert.ok(
    raw[raw.length - 1] === 0x0a,
    `stdout must end with the terminator of its last frame; anything else is a partial frame: ` +
      `${JSON.stringify(raw.subarray(-80).toString("utf8"))}`,
  );
  const lines = raw.toString("utf8").split("\n");
  lines.pop();
  return lines.map((line) => {
    const payload: unknown = JSON.parse(line);
    assert.ok(
      typeof payload === "object" && payload !== null && !Array.isArray(payload),
      `a frame is a JSON object, not ${JSON.stringify(line.slice(0, 80))}`,
    );
    const frame = payload as JsonObject;
    assert.equal(frame["protocol"], PROTOCOL_TOKEN, `every frame carries the protocol token`);
    return frame;
  });
}

describe("headless end-to-end against the installed xavet-service", function () {
  this.timeout(PROCESS_TIMEOUT_MS * 3);

  let service: string;
  let cli: string;
  let workspaceRoot: string;
  let temporaryParent: string;
  const spawned: ServiceProcess[] = [];

  /** Spawn a service, remembering it so a failed case cannot leave a child behind. */
  function start(env?: NodeJS.ProcessEnv): ServiceProcess {
    const started = new ServiceProcess(service, env);
    spawned.push(started);
    return started;
  }

  before(function () {
    service = resolveExecutable("xavet-service", "XAVET_SERVICE");
    cli = resolveExecutable("xavet", "XAVET_CLI");

    const repository = repositoryRoot();
    const fixtures = path.join(repository, "tools", "assessment", "fixtures");
    const contract = path.join(repository, "reference", "epb", "contract");
    // `realpathSync`, because the two front ends are deliberately *not* symmetric about path
    // resolution and the parity claim is about one input reaching both. `cli/main.py` resolves
    // `-w` with `Path.resolve()` before it calls the service; the protocol resolves nothing on the
    // client's behalf (`method-workspace-show-params.schema.json`), since a long-lived service has
    // no meaningful working directory to resolve against. On macOS `os.tmpdir()` is the symlink
    // `/var/...`, so an unresolved root would make the two descriptors disagree about a link rather
    // than about the contract.
    temporaryParent = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "xavet-protocol-e2e-")));
    workspaceRoot = path.join(temporaryParent, "workspace");

    // Materialized mode: every input is already committed, so nothing here depends on a document
    // generated outside the repository.
    runCli(cli, ["workspace", "init", "-w", workspaceRoot, "--actor", ACTOR, "--format", "json"]);
    runCli(cli, [
      "intake", "import-profile", "-w", workspaceRoot,
      "--profile", path.join(fixtures, "sut-profiles", "incomplete-profile.yaml"),
      "--actor", ACTOR, "--format", "json",
    ]);
    runCli(cli, [
      "intake", "import-reference", "-w", workspaceRoot,
      "--fact-manifest", path.join(contract, "fact-manifest.yaml"),
      "--rpc", path.join(contract, "reference-project-contract.yaml"),
      "--reference-manifest", path.join(fixtures, "reference-input", "incomplete-profile.manifest.yaml"),
      "--reference-payload", path.join(fixtures, "reference-input", "incomplete-profile.payload.yaml"),
      "--actor", ACTOR, "--format", "json",
    ]);
    runCli(cli, [
      "plan", "build", "-w", workspaceRoot,
      "--actor", ACTOR, "--detected-at", DETECTED_AT, "--format", "json",
    ]);
  });

  afterEach(async function () {
    for (const started of spawned.splice(0)) {
      await started.dispose();
    }
  });

  after(function () {
    if (fs.existsSync(temporaryParent)) {
      fs.rmSync(temporaryParent, { recursive: true, force: true });
    }
  });

  it("handshakes and answers all five read-only methods over real pipes", async function () {
    const server = start();

    const handshake = await server.client.initialize({
      client: "headless-e2e",
      client_version: "0.1.0",
    });
    assert.ok(handshake.server_version.length > 0, "the server names its own version");
    assert.equal(handshake.protocol_version.split(".")[0], "1", handshake.protocol_version);

    // A subset check, never an equality one: `methods` is an open capability list (extensibility
    // rule 3), so pinning its membership here would be the closed-set assumption that rule forbids.
    for (const { method } of PARITY) {
      assert.ok(server.client.supports(method), `${method} is advertised: ${handshake.methods}`);
    }

    for (const { method } of PARITY) {
      const result = await server.client.call(method, { root: workspaceRoot });
      assert.equal(result["ok"], true, `${method} answered ${JSON.stringify(result["issues"])}`);
      assert.ok(Array.isArray(result["issues"]), `${method} carries an issues list`);
      assert.ok(
        typeof result["data"] === "object" && result["data"] !== null,
        `${method} carries a data tree`,
      );
    }

    const { code, signal } = await server.close();
    assert.equal(code, 0, `clean EOF exits 0; stderr was:\n${server.stderr}`);
    assert.equal(signal, null);
    assert.deepEqual(
      server.stdinFaults.map((fault) => fault.message),
      [],
      "every request reached a process that was still reading",
    );

    // One whole frame per request, and nothing else on the stream.
    const frames = decodedFrames(server.stdout);
    assert.equal(frames.length, PARITY.length + 1);
    assert.deepEqual(server.uncorrelated, []);
  });

  it("agrees structurally with the CLI on every one of the five methods", async function () {
    const server = start();
    await server.client.initialize({ client: "headless-e2e", client_version: "0.1.0" });

    for (const { method, verb } of PARITY) {
      const overProtocol = await server.client.call(method, { root: workspaceRoot });
      const overCli: unknown = JSON.parse(
        runCli(cli, [...verb, "-w", workspaceRoot, "--format", "json"]),
      );
      // Structural, not byte-wise: the CLI prints indented key-sorted JSON and the protocol carries
      // the compact form inside an envelope. The claim is that one `Result` reached both.
      assert.deepStrictEqual(
        overProtocol,
        overCli,
        `${method} and \`xavet ${verb.join(" ")}\` describe different results`,
      );
    }

    const { code } = await server.close();
    assert.equal(code, 0);
  });

  it("shuts down cleanly when stdin closes, with no orphan and no signal", async function () {
    const server = start();
    await server.client.initialize({ client: "headless-e2e", client_version: "0.1.0" });
    await server.client.call("workspace.show", { root: workspaceRoot });

    const { code, signal } = await server.close();

    assert.equal(code, 0, `stdin EOF is the contract's shutdown; stderr was:\n${server.stderr}`);
    assert.equal(signal, null, "the process ended of its own accord, not by a signal");
    assert.equal(server.wasKilled, false, "nothing had to kill it");
    assert.deepEqual(
      server.stdinFaults.map((fault) => fault.message),
      [],
      "the server read every frame it was sent: a write that raised EPIPE means it had already gone",
    );
    // A process that had to be waited out would have failed the suite's timeout instead of
    // reaching here, so resolving at all is the "no orphan" half of the claim.
    assert.ok(server.stdout.length > 0);
  });

  it("keeps stderr out of the frame stream while a traceback is being written", async function () {
    const directory = path.join(temporaryParent, "fault");
    fs.mkdirSync(directory);
    fs.writeFileSync(path.join(directory, "sitecustomize.py"), FAULT_MODULE);
    const inherited = process.env["PYTHONPATH"];
    const server = start({
      ...process.env,
      PYTHONPATH: inherited ? `${directory}${path.delimiter}${inherited}` : directory,
    });
    await server.client.initialize({ client: "headless-e2e", client_version: "0.1.0" });

    // A `ValueError` is not a `WorkbenchError`, so the contract calls it `internal-error` and puts a
    // multi-line traceback on stderr while the session is still open.
    await assert.rejects(
      server.client.call("workspace.show", { root: workspaceRoot }),
      (error: unknown) => {
        assert.ok(error instanceof ProtocolError, `expected a ProtocolError, got ${String(error)}`);
        assert.equal(error.code, "internal-error");
        // Sanitized: the exception's own text never reaches the wire.
        assert.ok(!error.detail.includes("Traceback"), error.detail);
        assert.ok(!error.detail.includes(FAULT_TEXT), error.detail);
        return true;
      },
    );

    // The session survives it, and the very next request is served normally.
    const after = await server.client.call("scope.show", { root: workspaceRoot });
    assert.equal(after["ok"], true);

    const { code } = await server.close();
    assert.equal(code, 0);

    const logged = server.stderr;
    assert.ok(logged.includes("Traceback"), `the traceback goes to stderr:\n${logged}`);
    assert.ok(logged.includes(`ValueError: ${FAULT_TEXT}`), logged);

    // The two streams never merged: stdout is frames and only frames, and no line of the traceback
    // appears anywhere in it.
    const frames = decodedFrames(server.stdout);
    assert.equal(frames.length, 3, JSON.stringify(frames.map((frame) => frame["id"])));
    assert.ok(!server.stdout.toString("utf8").includes("Traceback"));
    assert.ok(!server.stdout.toString("utf8").includes(FAULT_TEXT));
    assert.deepEqual(server.uncorrelated, []);
  });

  it("answers a root with a NUL as an ordinary refusal, on every one of the five methods", async function () {
    const server = start();
    await server.client.initialize({ client: "headless-e2e", client_version: "0.1.0" });

    // No directory can have such a name, so it is one that is not there. The command line cannot
    // carry a NUL, which leaves the protocol as the only front end that can be asked.
    for (const { method } of PARITY) {
      const result = await server.client.call(method, { root: `${workspaceRoot}\u0000` });
      assert.equal(result["ok"], false, method);
      const issues = result["issues"] as JsonObject[];
      assert.deepEqual(issues.map((issue) => issue["code"]), ["workspace-not-found"], method);
    }

    const { code } = await server.close();
    assert.equal(code, 0);
    assert.ok(!server.stderr.includes("Traceback"), server.stderr);
  });

  it("discards an unterminated tail at EOF, reporting it to stderr and not to the wire", async function () {
    const server = start();
    await server.client.initialize({ client: "headless-e2e", client_version: "0.1.0" });

    // Framing rule 9: bytes with no LF are an incomplete read, not a rejected frame. Nothing is
    // answered for them, and the fact is logged -- to stderr, where it cannot corrupt the stream.
    server.writeRaw(
      Buffer.from(
        `{"protocol":"${PROTOCOL_TOKEN}","id":"99","method":"scope.show","params":{"root":"/x"}}`,
        "utf8",
      ),
    );

    const { code } = await server.close();
    assert.equal(code, 0);

    const frames = decodedFrames(server.stdout);
    assert.equal(frames.length, 1, "only the handshake was ever a whole frame");
    assert.ok(
      server.stderr.includes("unterminated frame is an incomplete read"),
      `the discard is logged:\n${server.stderr}`,
    );
    assert.deepEqual(server.uncorrelated, []);
  });
});
