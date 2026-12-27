/**
 * Owning the `xavet-service` process (M2Db-2, Task 3).
 *
 * `resolve.ts` decided *what* may be executed; this suite is about what happens once it has been.
 * A long-lived editor session is the environment where the cheap mistakes are expensive: a child
 * that outlives its window, a request that waits forever on a process that died, a traceback that
 * goes nowhere. Six properties, and none of them needs an editor:
 *
 * * **The command is spawned exactly as the resolver produced it**, arguments included, and the
 *   handshake this package's own `client.ts` performs is what makes the process usable.
 * * **stderr drains into an injected sink.** A `Notifier` -- `(level, message) => void` -- and not
 *   a `vscode.OutputChannel`: `extension.ts` adapts one, and this module must stay loadable in a
 *   tier where the `vscode` runtime does not exist at all.
 * * **Nothing hangs silently.** `client.ts` already arms a request deadline by default
 *   (`DEFAULT_REQUEST_TIMEOUT_MS`), so this manager's obligation is a *composition* one: surface
 *   that deadline as a typed failure, and never hand the client an option that disables it.
 * * **Dispose leaves no orphan.** Closing stdin is the contract's own shutdown; a child that
 *   ignores it is killed after a grace period rather than inherited by the editor. Four cases run
 *   against a **real** child process, because "no orphan" and "which signal" are claims about the
 *   operating system's process table and a fake cannot make either.
 * * **The child's working directory is pinned, and it is a security property.** An inherited cwd
 *   is the opened folder of a `code .` launch, and CPython puts that directory on `sys.path` ahead
 *   of `PYTHONPATH` -- so a workspace file could stand in for the real server module. Asserted
 *   over the port and again against a real child started from a directory this suite chose.
 * * **Exactly one process per workspace.** The pool hands the same process back for the same root
 *   and a separate one for a different root, which is what "disposed with the workspace" needs to
 *   even be sayable.
 *
 * The fake below implements the module's `SpawnedProcess` port rather than mimicking Node's
 * `ChildProcess`: the port exists precisely so that the manager's logic is testable without a
 * process, and a fake shaped like an `EventEmitter` would be testing the adapter twice.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import {
  DEFAULT_REQUEST_TIMEOUT_MS,
  PROTOCOL_TOKEN,
  ProtocolError,
} from "../../protocol/client";
import { JsonObject, encodeFrame, readFrames } from "../../protocol/framing";
import {
  CLIENT_IDENTITY,
  MAX_STDERR_LINE_CHARS,
  ProcessInput,
  ProcessOutput,
  SERVICE_WORKING_DIRECTORY,
  ServiceDisposedError,
  ServiceExitError,
  ServiceHandshakeError,
  ServiceProcess,
  ServiceProcessPool,
  ServiceUnresponsiveError,
  SpawnEnvironment,
  SpawnedProcess,
  exitGuidance,
  serviceSpawnEnvironment,
} from "../../service/process";
import { ServiceCommand } from "../../service/resolve";
import { moduleSpecifiers, vsCodeImports } from "../support/module-specifiers";
import { Notice, recorder } from "../support/notice-recorder";
import { packageRoot } from "../support/package-tree";
import { rejects } from "../support/protocol-harness";
import { V1_READ_ONLY_METHODS } from "../support/protocol-methods";

/**
 * How long the cases that start real child processes may take, all four together.
 *
 * A constant rather than a bare literal, for the reason `service.e2e.test.ts` states about
 * `PROCESS_TIMEOUT_MS`: a number written inline is a number nobody can find when a slow machine
 * makes it wrong. Generous because each of these spawns a real Node and waits out two grace
 * periods.
 */
const REAL_CHILD_TIMEOUT_MS = 30_000;

/** A resolved root, in the shape `activation/detect.ts` hands this manager: absolute, resolved. */
const ROOT = "/tmp/xavet-workspace";

/** The command a successful resolution produces, for the cases where its content is incidental. */
const COMMAND: ServiceCommand = {
  command: "/usr/local/bin/xavet-service",
  args: [],
  source: "path",
};

/** One of a fake child's output streams: a list of listeners and a way to feed them. */
class FakeOutput implements ProcessOutput {
  private readonly listeners: Array<(chunk: Buffer) => void> = [];

  onData(listener: (chunk: Buffer) => void): void {
    this.listeners.push(listener);
  }

  /** Deliver bytes as the operating system would -- to every listener, synchronously. */
  push(bytes: Buffer | string): void {
    const chunk = typeof bytes === "string" ? Buffer.from(bytes, "utf8") : bytes;
    for (const listener of [...this.listeners]) {
      listener(chunk);
    }
  }
}

/**
 * A child process this suite drives by hand.
 *
 * It answers the handshake when told to, keeps every byte written to its stdin, and reports whether
 * it was ended politely or killed -- which is the whole of what the shutdown claims are about.
 */
class FakeService implements SpawnedProcess {
  readonly stdout = new FakeOutput();
  readonly stderr = new FakeOutput();
  readonly stdin: ProcessInput;
  readonly writes: Buffer[] = [];

  pid: number | undefined = 4242;
  stdinEnded = false;
  kills = 0;
  /** Whether closing stdin makes this child exit, as a well-behaved service does. */
  exitsOnStdinEnd = true;
  /** What `stdin.end()` throws, when the case is about a shutdown that could not be started. */
  endFails: Error | null = null;
  /** What `kill()` throws, when the case is about a child that could not be signalled. */
  killFails: Error | null = null;

  private readonly closeListeners: Array<(code: number | null, signal: string | null) => void> = [];
  private readonly errorListeners: Array<(error: Error) => void> = [];
  private readonly stdinErrorListeners: Array<(error: Error) => void> = [];
  private ended = false;

  constructor() {
    this.stdin = {
      write: (bytes: Uint8Array): void => {
        this.writes.push(Buffer.from(bytes));
      },
      end: (): void => {
        if (this.endFails !== null) {
          throw this.endFails;
        }
        this.stdinEnded = true;
        if (this.exitsOnStdinEnd) {
          this.close(0, null);
        }
      },
      onError: (listener: (error: Error) => void): void => {
        this.stdinErrorListeners.push(listener);
      },
    };
  }

  onError(listener: (error: Error) => void): void {
    this.errorListeners.push(listener);
  }

  onClose(listener: (code: number | null, signal: string | null) => void): void {
    this.closeListeners.push(listener);
  }

  kill(): void {
    this.kills += 1;
    if (this.killFails !== null) {
      throw this.killFails;
    }
    // No signal parameter, because {@link SpawnedProcess.kill} has none: *which* signal is the
    // adapter's choice (`spawnLocalService` sends `SIGKILL`) and is unobservable at this seam. The
    // fake reports the close a real child would then produce, which is what `exitGuidance` reads.
    this.close(null, "SIGKILL");
  }

  /** End this child, once. A second close is what a real `close` event never is. */
  close(code: number | null, signal: string | null): void {
    if (this.ended) {
      return;
    }
    this.ended = true;
    for (const listener of [...this.closeListeners]) {
      listener(code, signal);
    }
  }

  /** Report a spawn fault the way `child_process` does: an `'error'` event. */
  fail(error: Error): void {
    for (const listener of [...this.errorListeners]) {
      listener(error);
    }
  }

  /** Report a failed write to stdin -- `EPIPE` against a process that has already gone. */
  failStdin(error: Error): void {
    for (const listener of [...this.stdinErrorListeners]) {
      listener(error);
    }
  }

  /** Every request frame the client has sent so far, decoded with the reader that wrote them. */
  get requests(): JsonObject[] {
    return readFrames(this.writes, { log: () => {} }).map((outcome) => {
      assert.equal(outcome.error, null, `a non-frame reached stdin: ${outcome.error?.message}`);
      return outcome.payload as JsonObject;
    });
  }

  /** The id of the request sent most recently, which is the one an answer must correlate with. */
  private get lastId(): string {
    const requests = this.requests;
    const last = requests[requests.length - 1];
    assert.ok(last !== undefined, "no request has been sent yet");
    const id = last["id"];
    assert.equal(typeof id, "string");
    return id as string;
  }

  /** Answer the outstanding request with a `result` frame. */
  respond(result: JsonObject): void {
    this.stdout.push(encodeFrame({ protocol: PROTOCOL_TOKEN, id: this.lastId, result }));
  }

  /** Answer the outstanding request with an `error` frame. */
  refuse(code: string, message: string): void {
    this.stdout.push(
      encodeFrame({ protocol: PROTOCOL_TOKEN, id: this.lastId, error: { code, message } }),
    );
  }

  /** Answer the handshake the way a v1.0 server does. */
  acceptHandshake(methods: readonly string[] = V1_READ_ONLY_METHODS): void {
    this.respond({
      server_version: "0.1.0",
      protocol_version: "1.0",
      methods: [...methods],
    });
  }
}

/** A `SpawnPort` over one fake, recording what it was asked to spawn. */
function spawner(child: FakeService = new FakeService()) {
  const spawned: Array<{
    command: string;
    args: readonly string[];
    environment: SpawnEnvironment;
  }> = [];
  return {
    child,
    spawned,
    spawn: (
      command: string,
      args: readonly string[],
      environment: SpawnEnvironment,
    ): SpawnedProcess => {
      spawned.push({ command, args: [...args], environment });
      return child;
    },
  };
}

/** A started service over a fake child: spawned, handshaken, ready to be called. */
async function started(options: {
  readonly child?: FakeService;
  readonly command?: ServiceCommand;
  readonly requestTimeoutMs?: number;
} = {}): Promise<{
  service: ServiceProcess;
  child: FakeService;
  notices: Notice[];
}> {
  const port = spawner(options.child ?? new FakeService());
  const { notify, notices } = recorder();
  const service = new ServiceProcess({
    root: ROOT,
    command: options.command ?? COMMAND,
    notify,
    spawn: port.spawn,
    ...(options.requestTimeoutMs === undefined
      ? {}
      : { requestTimeoutMs: options.requestTimeoutMs }),
  });
  const negotiation = service.start();
  port.child.acceptHandshake();
  await negotiation;
  return { service, child: port.child, notices };
}

/**
 * Let the manager's own awaits run.
 *
 * `call()` waits on the negotiated session before it sends anything, so the request frame reaches
 * the child a microtask after the call is made. A test that answered synchronously would be
 * answering the handshake a second time.
 */
async function inFlight(): Promise<void> {
  await new Promise<void>((resolve) => setImmediate(resolve));
}

describe("spawning the resolved service command", () => {
  it("spawns exactly what the resolver produced, arguments included", async () => {
    const port = spawner();
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: {
        command: "/opt/venv/bin/python",
        args: ["-m", "tools.assessment.workbench.protocol.server"],
        source: "python-module",
      },
      notify,
      spawn: port.spawn,
    });

    assert.deepEqual(
      port.spawned.map(({ command, args }) => ({ command, args })),
      [
        {
          command: "/opt/venv/bin/python",
          args: ["-m", "tools.assessment.workbench.protocol.server"],
        },
      ],
    );
    await service.dispose();
  });

  it("never lets the child inherit the working directory the editor was launched in", async () => {
    // The security property, and the one the resolver cannot state on its own. `spawn` used to be
    // called with no options at all, so the child inherited the extension host's working directory
    // -- which is the *opened folder* whenever VS Code was launched as `code .`. For `python -m`
    // CPython puts that directory on `sys.path` ahead of `PYTHONPATH`, so a workspace carrying
    // `tools/assessment/workbench/protocol/server.py` had its own file executed in place of the
    // real module: `resolve.ts` refuses to let a workspace *name* the program, and this handed the
    // same power back by letting it supply the code.
    const port = spawner();
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: {
        command: "/opt/venv/bin/python",
        args: ["-m", "tools.assessment.workbench.protocol.server"],
        source: "python-module",
      },
      notify,
      spawn: port.spawn,
    });

    const spawned = port.spawned[0];
    assert.ok(spawned !== undefined);
    assert.equal(spawned.environment.cwd, SERVICE_WORKING_DIRECTORY);
    assert.notEqual(
      spawned.environment.cwd,
      process.cwd(),
      "the child was handed the working directory of whoever launched the editor",
    );
    assert.ok(
      path.isAbsolute(spawned.environment.cwd) && fs.existsSync(spawned.environment.cwd),
      `${spawned.environment.cwd} is not a directory a child can be started in`,
    );
    await service.dispose();
  });

  it("disables the interpreter's implicit path entry, and only for the interpreter route", () => {
    // Defence in depth behind the cwd pin, and pointed at the one branch whose `sys.path[0]` is the
    // working directory at all: a console script's is its own `bin` directory. Every
    // supported Python knows the variable (it arrived in 3.11), but `xavet.pythonPath` can name an
    // older interpreter. Measured on CPython 3.9: it ignores the variable and rejects the
    // equivalent `-P` flag outright, which is why the flag is not used and why the cwd pin is what
    // actually carries the guarantee.
    const interpreter = serviceSpawnEnvironment(
      { command: "/opt/venv/bin/python", args: ["-m", "server"], source: "python-module" },
      { PATH: "/usr/bin", PYTHONPATH: "/opt/xavet" },
    );
    assert.equal(interpreter.env["PYTHONSAFEPATH"], "1");
    // Inherited, not replaced: the interpreter route needs `PYTHONPATH` to find the module at all,
    // and `PYTHONSAFEPATH` does not touch it.
    assert.equal(interpreter.env["PYTHONPATH"], "/opt/xavet");
    assert.equal(interpreter.env["PATH"], "/usr/bin");

    for (const source of ["user-setting", "path"] as const) {
      const script = serviceSpawnEnvironment(
        { command: "/usr/bin/xavet-service", args: [], source },
        { PATH: "/usr/bin" },
      );
      assert.equal(script.env["PYTHONSAFEPATH"], undefined, source);
      assert.equal(script.cwd, SERVICE_WORKING_DIRECTORY, source);
    }
  });

  it("adds no PYTHONPATH of its own, which is what makes the branch mean what it says", () => {
    // The shipped behaviour, pinned so it stays the behaviour the documentation describes. The
    // interpreter branch is for an interpreter whose *own* environment has the distribution
    // installed; the extension has no directory it could honestly add here, because the only one
    // near at hand is the workspace, and a workspace may not supply what gets executed. Both
    // real-service test tiers set `PYTHONPATH` themselves, so without this case nothing would
    // notice the day the extension started setting it too.
    const environment = serviceSpawnEnvironment(
      {
        command: "/opt/venv/bin/python",
        args: ["-m", "tools.assessment.workbench.protocol.server"],
        source: "python-module",
      },
      { PATH: "/usr/bin" },
    );

    assert.equal(environment.env["PYTHONPATH"], undefined, JSON.stringify(environment.env));
    assert.deepEqual(
      Object.keys(environment.env).sort(),
      ["PATH", "PYTHONSAFEPATH"],
      "the interpreter branch's environment gained a variable nobody documented",
    );
  });

  it("negotiates the session and exposes the capability list the server advertised", async () => {
    const { service, child } = await started();

    const handshake = child.requests[0];
    assert.ok(handshake !== undefined);
    assert.equal(handshake["method"], "session.initialize");
    assert.equal(handshake["protocol"], PROTOCOL_TOKEN);

    assert.deepEqual([...service.capabilities], [...V1_READ_ONLY_METHODS]);
    assert.equal(service.supports("workspace.show"), true);
    // No local vocabulary: what the server did not advertise is not available, whatever its name.
    assert.equal(service.supports("plan.review.confirm"), false);

    await service.dispose();
  });

  it("negotiates once however many times it is started", async () => {
    const { service, child } = await started();
    await service.start();
    await service.start();

    assert.equal(
      child.requests.filter((frame) => frame["method"] === "session.initialize").length,
      1,
    );
    await service.dispose();
  });

  it("carries the workspace root on every call, and lets no caller replace it", async () => {
    const { service, child } = await started();

    const answered = service.call("workspace.show");
    await inFlight();
    child.respond({ ok: true, data: {}, issues: [] });
    await answered;

    const overridden = service.call("scope.show", { root: "/somewhere/else" });
    await inFlight();
    child.respond({ ok: true, data: {}, issues: [] });
    await overridden;

    const calls = child.requests.filter((frame) => frame["method"] !== "session.initialize");
    assert.equal(calls.length, 2);
    for (const frame of calls) {
      assert.deepEqual(frame["params"], { root: ROOT });
    }
    await service.dispose();
  });

  it("hands a refusal back as the protocol's own error, not as a manager fault", async () => {
    // An `error` frame is the contract answering; wrapping it would hide the code the caller needs.
    const { service, child } = await started();

    const answered = service.call("workspace.show");
    await inFlight();
    child.refuse("workspace-not-found", "no workspace at that root");
    const fault = await rejects(answered, ProtocolError);

    assert.equal(fault.code, "workspace-not-found");
    await service.dispose();
  });
});

describe("the service's stderr", () => {
  it("drains into the injected notifier, a line at a time", async () => {
    const { service, child, notices } = await started();

    child.stderr.push("first line\nsecond line\n");

    assert.deepEqual(
      notices.filter(({ message }) => message.includes("line")).map(({ message }) => message),
      ["first line", "second line"],
    );
    await service.dispose();
  });

  it("reports a log line as informational, not as something that interrupts", async () => {
    // The *level*, which nothing used to assert: every case destructured `[, message]` and threw
    // the level away. Reporting each Python log line as `"error"` -- a popup per line -- would have
    // passed the whole suite, and this is the sink `extension.ts` turns into a notification.
    const { service, child, notices } = await started();

    child.stderr.push("INFO xavet.service.protocol serving on stdio\n");

    assert.deepEqual(notices, [
      { level: "info", message: "INFO xavet.service.protocol serving on stdio" },
    ]);
    await service.dispose();
  });

  it("never splits a character that arrived in two chunks", async () => {
    const { service, child, notices } = await started();

    // A traceback is UTF-8 and a pipe splits on byte boundaries, so a decoder that ran per chunk
    // would report two replacement characters where the service wrote one letter.
    const encoded = Buffer.from("é\n", "utf8");
    child.stderr.push(encoded.subarray(0, 1));
    child.stderr.push(encoded.subarray(1));

    assert.deepEqual(
      notices.map(({ message }) => message).filter((message) => message.length > 0),
      ["é"],
    );
    await service.dispose();
  });

  it("reports a last line that had no terminator when the process ends", async () => {
    const { service, child, notices } = await started();

    child.stderr.push("dying words");
    // Copied, because `deepEqual` narrows what it is handed and `notices` is read again below.
    assert.deepEqual([...notices], [], "nothing is reported while the line may still grow");

    await service.dispose();

    assert.ok(
      notices.some(({ message }) => message === "dying words"),
      JSON.stringify(notices),
    );
  });

  it("caps one unterminated line rather than buffering it without bound", async () => {
    // stdout is bounded by `MAX_FRAME_BYTES`; stderr is unframed, so a child that writes and never
    // writes a newline -- a malfunctioning one, or one drawing a progress bar out of `\r` -- would
    // otherwise grow this buffer for as long as it ran.
    const { service, child, notices } = await started();

    child.stderr.push("x".repeat(MAX_STDERR_LINE_CHARS + 1));

    assert.equal(notices.length, 1, JSON.stringify(notices.map(({ level }) => level)));
    const only = notices[0];
    assert.ok(only !== undefined);
    assert.equal(only.level, "info");
    assert.ok(only.message.startsWith("x".repeat(MAX_STDERR_LINE_CHARS)), "the head is reported");
    assert.match(only.message, /truncated/);
    // What proves the buffer was released rather than merely reported from: the *next* chunk is a
    // fresh start, and its own overflow reports again instead of one ever-growing line.
    child.stderr.push("y".repeat(MAX_STDERR_LINE_CHARS + 1));
    assert.equal(notices.length, 2);
    assert.ok(String(notices[1]?.message).startsWith("y".repeat(MAX_STDERR_LINE_CHARS)));

    await service.dispose();
  });

  it("discards the rest of a truncated line instead of reporting it in pieces", async () => {
    const { service, child, notices } = await started();

    child.stderr.push("x".repeat(MAX_STDERR_LINE_CHARS + 1));
    assert.equal(notices.length, 1);
    // The tail of the same line, and then a line of its own.
    child.stderr.push("still the same line\nand a new one\n");

    assert.deepEqual(
      notices.slice(1).map(({ message }) => message),
      ["and a new one"],
    );
    await service.dispose();
  });

  it("does not report the tail of a truncated line as the last unterminated one", async () => {
    const { service, child, notices } = await started();

    child.stderr.push("x".repeat(MAX_STDERR_LINE_CHARS + 1));
    child.stderr.push("the rest of that same line, never terminated");

    await service.dispose();

    assert.equal(
      notices.filter(({ message }) => message.includes("the rest of that same line")).length,
      0,
      JSON.stringify(notices.map(({ message }) => message.slice(0, 40))),
    );
  });
});

describe("what the process manager says about the protocol layer", () => {
  it("reports a line that is not a frame as a warning rather than dropping it", async () => {
    // `client.ts`'s `log` port is wired straight into the notifier, and nothing exercised it: a
    // service writing prose to stdout -- a stray `print`, a Python warning -- would otherwise be
    // discarded in silence, which is the one failure mode a stdio protocol cannot afford.
    const { service, child, notices } = await started();

    child.stdout.push("this is not a frame\n");

    assert.ok(
      notices.some(({ level, message }) => level === "warning" && /not a frame|discard/i.test(message)),
      JSON.stringify(notices),
    );
    await service.dispose();
  });

  it("reports an answer correlated to nothing as a warning", async () => {
    // The `onUncorrelated` port, likewise wired and likewise never driven. An answer whose id
    // belongs to no outstanding request means the two sides disagree about the session.
    const { service, child, notices } = await started();

    child.stdout.push(
      encodeFrame({ protocol: PROTOCOL_TOKEN, id: "an-id-nobody-asked-for", result: {} }),
    );

    assert.ok(
      notices.some(({ level, message }) => level === "warning" && /an-id-nobody-asked-for/.test(message)),
      JSON.stringify(notices),
    );
    await service.dispose();
  });

  it("announces itself with this client's own identity on the wire", async () => {
    // Dropping `identity` from the client options would make the extension announce itself as
    // `"headless"`, which is what the server's own logs would then record.
    const { service, child } = await started();

    const handshake = child.requests[0];
    assert.ok(handshake !== undefined);
    const params = handshake["params"] as JsonObject | undefined;
    assert.equal(params?.["client"], CLIENT_IDENTITY.client);
    assert.equal(CLIENT_IDENTITY.client, "xavet-vscode");
    await service.dispose();
  });
});

describe("a service that stops answering", () => {
  it("surfaces the client's own request deadline as a typed failure", async () => {
    // Composition, not a second timeout: `client.ts` arms the deadline, and the manager's job is to
    // let it fire and to name what it means.
    const { service, notices } = await started({ requestTimeoutMs: 40 });

    const fault = await rejects(service.call("workspace.show"), ServiceUnresponsiveError);

    assert.equal(fault.timeoutMs, 40);
    assert.ok(/workspace\.show/.test(fault.message), fault.message);
    assert.ok(
      notices.some(({ level }) => level === "error"),
      JSON.stringify(notices),
    );
    await service.dispose();
  });

  it("uses the client's default deadline when the caller names none", async () => {
    const { service } = await started();
    assert.equal(service.requestTimeoutMs, DEFAULT_REQUEST_TIMEOUT_MS);
    await service.dispose();
  });

  it("refuses to be constructed with a deadline that disables the deadline", () => {
    // `client.ts` reads `0` -- or any non-positive or non-finite value -- as "wait forever", which
    // is exactly the silent hang this task exists to rule out. Refusing here is what makes "never
    // passes an option disabling it" a property of the manager rather than of its callers.
    const { notify } = recorder();
    for (const requestTimeoutMs of [0, -1, Number.NaN, Number.POSITIVE_INFINITY]) {
      assert.throws(
        () =>
          new ServiceProcess({
            root: ROOT,
            command: COMMAND,
            notify,
            spawn: spawner().spawn,
            requestTimeoutMs,
          }),
        RangeError,
        `${String(requestTimeoutMs)} was accepted`,
      );
    }
  });
});

describe("a service that exits unexpectedly", () => {
  it("rejects the request in flight with a typed exit error naming the code", async () => {
    const { service, child, notices } = await started();

    const answered = service.call("workspace.show");
    await inFlight();
    child.close(3, null);

    const fault = await rejects(answered, ServiceExitError);
    assert.equal(fault.code, 3);
    assert.equal(fault.signal, null);
    assert.ok(
      notices.some(({ level, message }) => level === "error" && message.includes("3")),
      JSON.stringify(notices),
    );
    await service.dispose();
  });

  it("answers every later call with the same failure rather than hanging", async () => {
    const { service, child } = await started();
    child.close(1, null);

    const fault = await rejects(service.call("scope.show"), ServiceExitError);
    assert.equal(fault.code, 1);
    await service.dispose();
  });

  it("reports a signal death as a signal rather than as an exit code", async () => {
    const { service, child } = await started();
    child.close(null, "SIGSEGV");

    const fault = await rejects(service.call("scope.show"), ServiceExitError);
    assert.equal(fault.code, null);
    assert.equal(fault.signal, "SIGSEGV");
    await service.dispose();
  });

  it("says what a code-1 exit on the interpreter branch almost always is", async () => {
    // The one failure this layer can explain and the exit code cannot. `xavet.pythonPath` runs
    // `-m <module>`, the child runs in the extension's own installation directory, and nothing puts
    // a checkout on `PYTHONPATH` -- so an interpreter that cannot import the distribution prints a
    // `ModuleNotFoundError` and exits 1. Bare, that reaches the user as "exited unexpectedly with
    // code 1" about a setting they had every reason to think was enough.
    const { service, child, notices } = await started({
      command: {
        command: "/opt/venv/bin/python",
        args: ["-m", "tools.assessment.workbench.protocol.server"],
        source: "python-module",
      },
    });
    child.close(1, null);

    const fault = await rejects(service.call("scope.show"), ServiceExitError);
    assert.ok(/PYTHONPATH/.test(fault.message), fault.message);
    assert.ok(/pip install/.test(fault.message), fault.message);
    assert.ok(/ModuleNotFoundError/.test(fault.message), fault.message);
    assert.ok(
      notices.some(({ level, message }) => level === "error" && /pip install/.test(message)),
      JSON.stringify(notices),
    );
    await service.dispose();
  });

  it("offers that guidance only where there is a guess worth making", () => {
    const interpreter = {
      command: "/opt/venv/bin/python",
      args: ["-m", "tools.assessment.workbench.protocol.server"],
      source: "python-module",
    } as const;

    assert.ok(exitGuidance(interpreter, 1, null) !== null);
    // A clean exit is not a failure, a signal is not an import error, and a console script that
    // exits 1 failed for a reason this module does not know. Guessing at those would put a
    // paragraph about `pip install` in front of a user whose problem is something else entirely.
    assert.equal(exitGuidance(interpreter, 0, null), null);
    assert.equal(exitGuidance(interpreter, null, "SIGSEGV"), null);
    assert.equal(
      exitGuidance({ command: "/usr/bin/xavet-service", args: [], source: "path" }, 1, null),
      null,
    );
    assert.equal(
      exitGuidance({ command: "/usr/bin/xavet-service", args: [], source: "user-setting" }, 1, null),
      null,
    );
  });

  it("reports a failed spawn instead of waiting for a handshake that cannot arrive", async () => {
    const port = spawner();
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: COMMAND,
      notify,
      spawn: port.spawn,
      // Far longer than this case may take: the spawn fault must end the wait, not the deadline.
      requestTimeoutMs: 60_000,
    });

    const negotiation = service.start();
    port.child.fail(Object.assign(new Error("spawn ENOENT"), { code: "ENOENT" }));

    const fault = await rejects(negotiation, ServiceHandshakeError);
    assert.ok(/ENOENT/.test(fault.message), fault.message);
    await service.dispose();
  });

  it("does not treat a write to a dead process as a crash of the editor", async () => {
    // An unhandled `'error'` on stdin takes the whole extension host down; a service that died is
    // a notice, not a fault of ours.
    const { service, child, notices } = await started();

    child.failStdin(Object.assign(new Error("write EPIPE"), { code: "EPIPE" }));

    assert.ok(
      notices.some(({ message }) => message.includes("EPIPE")),
      JSON.stringify(notices),
    );
    await service.dispose();
  });
});

describe("a handshake that fails", () => {
  it("is reported as a typed failure and leaves no child running", async () => {
    const port = spawner();
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: COMMAND,
      notify,
      spawn: port.spawn,
    });

    const negotiation = service.start();
    // A result the contract has no room for: `methods` is required, so this is terminal rather than
    // retryable, and the session it would have opened is not one either side is in.
    port.child.respond({ server_version: "0.1.0", protocol_version: "1.0" });

    await rejects(negotiation, ServiceHandshakeError);
    assert.equal(port.child.stdinEnded, true, "the child was shut down, not left running");
    assert.equal(service.disposed, true);
  });

  it("reports a refusal the same way, once the retry the contract keeps open is spent", async () => {
    const port = spawner();
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: COMMAND,
      notify,
      spawn: port.spawn,
    });

    const negotiation = service.start();
    port.child.refuse("params-invalid", "client_version is required");

    const fault = await rejects(negotiation, ServiceHandshakeError);
    assert.ok(/params-invalid/.test(fault.message), fault.message);
    assert.equal(port.child.stdinEnded, true);
  });

  it("refuses every later call rather than pretending a session exists", async () => {
    const port = spawner();
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: COMMAND,
      notify,
      spawn: port.spawn,
    });

    const negotiation = service.start();
    port.child.respond({ server_version: "0.1.0", protocol_version: "1.0" });
    await rejects(negotiation, ServiceHandshakeError);

    await rejects(service.call("workspace.show"), ServiceDisposedError);
  });
});

describe("disposing a service", () => {
  it("closes stdin -- the contract's own shutdown -- before reaching for a signal", async () => {
    const { service, child } = await started();

    await service.dispose();

    assert.equal(child.stdinEnded, true);
    assert.equal(child.kills, 0, "a service that exits on EOF is never killed");
    assert.equal(service.wasKilled, false);
    assert.equal(service.disposed, true);
  });

  it("calls a clean shutdown clean, even when the child closes inside `stdin.end()`", async () => {
    // The fake closes synchronously, which is exactly the ordering the flag exists for: `dispose()`
    // assigns `this.disposal ??= this.shutDown()`, so `disposal` is still `null` throughout
    // `shutDown()`'s prologue and a close observed there used to read as *unexpected* -- a
    // `ServiceExitError` and an error popup on a perfectly clean teardown. A real child never
    // closes synchronously, so production was saved only by the event arriving a tick later.
    const { service, notices } = await started();

    await service.dispose();

    assert.deepEqual(
      notices.filter(({ level }) => level === "error"),
      [],
      "a clean shutdown was reported as a failure",
    );
    assert.ok(!notices.some(({ message }) => /exited unexpectedly/i.test(message)));
  });

  it("says so, once, when closing the child's input fails", async () => {
    const port = spawner();
    port.child.endFails = new Error("EPIPE");
    const { notify, notices } = recorder();
    const service = new ServiceProcess({ root: ROOT, command: COMMAND, notify, spawn: port.spawn, shutdownGraceMs: 10 });
    const negotiation = service.start();
    port.child.acceptHandshake();
    await negotiation;

    await service.dispose();

    assert.ok(
      notices.some(({ level, message }) => level === "warning" && /closing the XAVET service/.test(message)),
      JSON.stringify(notices),
    );
  });

  it("says so when the signal itself fails, and still gives up rather than waiting forever", async () => {
    const port = spawner();
    port.child.exitsOnStdinEnd = false;
    port.child.killFails = new Error("ESRCH");
    const { notify, notices } = recorder();
    const service = new ServiceProcess({ root: ROOT, command: COMMAND, notify, spawn: port.spawn, shutdownGraceMs: 10 });
    const negotiation = service.start();
    port.child.acceptHandshake();
    await negotiation;

    await service.dispose();

    assert.ok(
      notices.some(({ level, message }) => level === "warning" && /signalling the XAVET service/.test(message)),
      JSON.stringify(notices),
    );
    // The child never went, so every request in flight is told rather than left waiting on a
    // process this manager has stopped watching.
    await rejects(service.call("workspace.show"), ServiceDisposedError);
  });

  it("is idempotent, and refuses calls afterwards", async () => {
    const { service, child } = await started();

    await service.dispose();
    await service.dispose();

    assert.equal(child.kills, 0);
    await rejects(service.call("workspace.show"), ServiceDisposedError);
  });

  it("still gives a child that faulted after starting its grace period", async () => {
    // `'error'` is not only "the spawn never happened": `child.on('error')` also fires for a fault
    // raised against a child that is running -- a `kill` the operating system refused, say. The
    // manager used to settle its "the process has ended" promise for that case too, so the shutdown
    // sequence found the wait already over, skipped both grace periods and the signal between them,
    // and `dispose()` resolved over a child that was still alive. Only a spawn that produced no pid
    // has nothing to wait for.
    const port = spawner();
    port.child.exitsOnStdinEnd = false;
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: COMMAND,
      notify,
      spawn: port.spawn,
      shutdownGraceMs: 500,
    });
    const negotiation = service.start();
    port.child.acceptHandshake();
    await negotiation;
    port.child.fail(new Error("kill EPERM"));
    assert.ok(port.child.pid !== undefined, "this case is about a child that really started");

    // A well-behaved child, a moment late: it stops on its own inside the grace period it is owed.
    const disposal = service.dispose();
    setTimeout(() => port.child.close(0, null), 20);
    await disposal;

    assert.equal(port.child.stdinEnded, true);
    assert.equal(service.wasKilled, false, "the grace period the child needed was skipped");
    assert.equal(port.child.kills, 0);
  });

  it("kills a child that ignores the end of its input", async () => {
    const port = spawner();
    port.child.exitsOnStdinEnd = false;
    const { notify } = recorder();
    const service = new ServiceProcess({
      root: ROOT,
      command: COMMAND,
      notify,
      spawn: port.spawn,
      shutdownGraceMs: 20,
    });
    const negotiation = service.start();
    port.child.acceptHandshake();
    await negotiation;

    await service.dispose();

    assert.equal(port.child.stdinEnded, true, "the polite shutdown is tried first");
    // Once, not twice: the polite shutdown is tried first and the signal is the fallback, so a
    // second kill would mean the grace period bought nothing. *Which* signal is not visible here
    // -- `SpawnedProcess.kill()` takes none -- and is asserted against a real child below, where
    // it is the operating system that answers.
    assert.equal(port.child.kills, 1);
    assert.equal(service.wasKilled, true);
  });
});

describe("disposing a real child process", function () {
  // The four cases the fake cannot make: "no orphan", "which signal" and "which directory" are all
  // claims about the operating system, and only a process that is really there can really be gone.
  this.timeout(REAL_CHILD_TIMEOUT_MS);

  /** A node child that never answers a frame; the argument decides how it treats stdin's EOF. */
  function child(script: string): ServiceCommand {
    return { command: process.execPath, args: ["-e", script], source: "user-setting" };
  }

  /** Whether the operating system still knows this pid. Signal 0 asks without delivering. */
  function alive(pid: number): boolean {
    try {
      process.kill(pid, 0);
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Every real child a case started, cleaned up whether or not the case reached its own `dispose`.
   *
   * The suite whose subject is "leaves no orphan behind" was itself leaking one: an assertion
   * failing before `service.dispose()` left the child running for as long as the test process did.
   */
  const started_: ServiceProcess[] = [];

  function owning(service: ServiceProcess): ServiceProcess {
    started_.push(service);
    return service;
  }

  afterEach(async () => {
    const owned = started_.splice(0, started_.length);
    await Promise.all(owned.map(async (service) => service.dispose()));
  });

  it("leaves no orphan behind, even for a child that ignores EOF and SIGTERM", async () => {
    // The child ignores *both* polite endings, which is what makes `spawnLocalService`'s
    // "`SIGKILL` rather than `SIGTERM`" observable: a handler on `SIGTERM` overrides Node's
    // default terminate, so a manager that asked politely a second time would leave this pid
    // alive and the assertion below would fail. The fake-child seam cannot make this claim --
    // `SpawnedProcess.kill()` carries no signal -- so the operating system makes it instead.
    const { notify } = recorder();
    const service = owning(
      new ServiceProcess({
        root: ROOT,
        command: child(
          "process.on('SIGTERM', () => {}); process.stdin.resume(); setInterval(() => {}, 1000);",
        ),
        notify,
        shutdownGraceMs: 200,
      }),
    );
    const pid = service.pid;
    assert.ok(pid !== undefined && pid > 0, "the child really started");
    assert.equal(alive(pid), true);

    await service.dispose();

    assert.equal(service.wasKilled, true);
    assert.equal(alive(pid), false, `pid ${pid} outlived its owner`);
  });

  it("lets a well-behaved child exit on its own, unsignalled", async () => {
    const { notify } = recorder();
    const service = owning(
      new ServiceProcess({
        root: ROOT,
        command: child("process.stdin.on('end', () => process.exit(0)); process.stdin.resume();"),
        notify,
        shutdownGraceMs: 10_000,
      }),
    );
    const pid = service.pid;
    assert.ok(pid !== undefined);

    await service.dispose();

    assert.equal(service.wasKilled, false, "closing stdin was enough");
    assert.equal(alive(pid), false);
  });

  it("leaves no child running when the handshake never arrives", async () => {
    const { notify } = recorder();
    const service = owning(
      new ServiceProcess({
        root: ROOT,
        command: child("process.stdin.resume(); setInterval(() => {}, 1000);"),
        notify,
        requestTimeoutMs: 200,
        shutdownGraceMs: 200,
      }),
    );
    const pid = service.pid;
    assert.ok(pid !== undefined);

    await rejects(service.start(), ServiceHandshakeError);

    assert.equal(service.disposed, true);
    assert.equal(alive(pid), false, `pid ${pid} outlived a failed handshake`);
  });

  it("starts a real child outside the directory the test process is sitting in", async () => {
    // The same claim as the fake-child case above, made against the operating system: `spawn`'s
    // options are what the child's `process.cwd()` reports, and a port that recorded the right
    // options while the real spawner ignored them would pass the case above forever. The temporary
    // directory stands in for the opened folder of a `code .` launch -- the directory an inherited
    // cwd would have put on the interpreter's `sys.path`, ahead of `PYTHONPATH`.
    const opened = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "xavet-cwd-")));
    const entered = process.cwd();
    process.chdir(opened);
    try {
      const { notify, notices } = recorder();
      const service = owning(
        new ServiceProcess({
          root: ROOT,
          // Reports its own working directory on stderr, which this manager drains into the
          // notifier, and then stays alive so that the reading is not a race with its exit.
          command: child(
            "process.stderr.write(process.cwd() + '\\n'); process.stdin.resume(); " +
              "setInterval(() => {}, 1000);",
          ),
          notify,
          shutdownGraceMs: 200,
        }),
      );
      const reported = await reportedLine(notices);
      await service.dispose();

      assert.equal(
        fs.realpathSync(reported),
        fs.realpathSync(SERVICE_WORKING_DIRECTORY),
        "the child did not start in the directory this extension pins",
      );
      assert.notEqual(
        fs.realpathSync(reported),
        opened,
        "the child inherited the working directory, which is the opened folder under `code .`",
      );
    } finally {
      process.chdir(entered);
      fs.rmSync(opened, { recursive: true, force: true });
    }
  });

  /** The first informational notice, once the child's stderr has reached the notifier. */
  async function reportedLine(notices: Notice[]): Promise<string> {
    const deadline = Date.now() + 10_000;
    for (;;) {
      const line = notices.find(({ level }) => level === "info");
      if (line !== undefined) {
        return line.message;
      }
      if (Date.now() > deadline) {
        throw new Error("the child never reported its working directory");
      }
      await new Promise<void>((resolve) => setTimeout(resolve, 10));
    }
  }
});

describe("one service process per workspace", () => {
  /** A pool whose spawn port hands out a fresh fake each time and records every one. */
  function pool(
    options: { readonly shutdownGraceMs?: number; readonly requestTimeoutMs?: number } = {},
  ): {
    pool: ServiceProcessPool;
    children: FakeService[];
  } {
    const children: FakeService[] = [];
    const { notify } = recorder();
    return {
      pool: new ServiceProcessPool({
        command: COMMAND,
        notify,
        spawn: (): SpawnedProcess => {
          const created = new FakeService();
          children.push(created);
          return created;
        },
        ...(options.shutdownGraceMs === undefined
          ? {}
          : { shutdownGraceMs: options.shutdownGraceMs }),
        ...(options.requestTimeoutMs === undefined
          ? {}
          : { requestTimeoutMs: options.requestTimeoutMs }),
      }),
      children,
    };
  }

  it("hands the same process back for the same root, spawning once", async () => {
    const { pool: services, children } = pool();

    const first = services.forWorkspace(ROOT);
    const second = services.forWorkspace(ROOT);

    assert.equal(first, second);
    assert.equal(children.length, 1);
    await services.dispose();
  });

  it("replaces a process that disposed itself, so one failure is not permanent", async () => {
    // A failed handshake disposes its own child, and the pool used to hand that corpse back for
    // the rest of the window's life: every later call answered `ServiceDisposedError`, and
    // `xavet.refresh` could not recover. Replacing it is safe precisely because a disposed process
    // owns nothing.
    const { pool: services, children } = pool();

    const first = services.forWorkspace(ROOT);
    const negotiation = first.start();
    const child = children[0];
    assert.ok(child !== undefined);
    child.refuse("handshake-failed", "the session could not be negotiated");
    await rejects(negotiation, ServiceHandshakeError);
    assert.equal(first.disposed, true);

    const second = services.forWorkspace(ROOT);

    assert.notEqual(second, first);
    assert.equal(second.disposed, false);
    assert.equal(children.length, 2);
    assert.deepEqual([...services.roots], [ROOT]);
    await services.dispose();
  });

  it("replaces a process that crashed after its handshake, which nobody disposes", async () => {
    // The likeliest real service fault is not a refused handshake: it is a child that segfaults, is
    // OOM-killed, or is killed by the user *after* a successful negotiation. Nothing disposes that
    // one -- the close handler records the exit and ends the client -- so a pool that only refuses
    // to reuse a *disposed* process kept handing the corpse back, every view pinned to
    // `service-unavailable`, and `xavet.refresh` could not recover it short of a window reload.
    const { pool: services, children } = pool();

    const first = services.forWorkspace(ROOT);
    const negotiation = first.start();
    const child = children[0];
    assert.ok(child !== undefined);
    child.acceptHandshake();
    await negotiation;

    child.close(null, "SIGSEGV");

    assert.equal(first.disposed, false, "nobody disposed it, which is the whole case");
    assert.equal(first.failed, true);
    await rejects(first.call("workspace.show"), ServiceExitError);

    const second = services.forWorkspace(ROOT);

    assert.notEqual(second, first, "the pool handed back the corpse");
    assert.equal(second.failed, false);
    assert.equal(children.length, 2);
    assert.deepEqual([...services.roots], [ROOT]);
    await services.dispose();
  });

  it("reports the pids it owns without starting anything to find out", async () => {
    // `WorkbenchApi.servicePids` reads this. Going through `forWorkspace` would *create* a process
    // for every root the pool knows, which turns "nothing was spawned yet" into a side effect.
    const { pool: services, children } = pool();

    assert.deepEqual([...services.pids], []);
    assert.equal(children.length, 0);

    services.forWorkspace(ROOT);

    assert.deepEqual([...services.pids], [4242]);
    assert.equal(children.length, 1);
    await services.dispose();
  });

  it("keeps a separate process per root", async () => {
    const { pool: services, children } = pool();

    const first = services.forWorkspace(ROOT);
    const second = services.forWorkspace("/tmp/another-workspace");

    assert.notEqual(first, second);
    assert.equal(children.length, 2);
    assert.deepEqual([...services.roots].sort(), [ROOT, "/tmp/another-workspace"].sort());
    await services.dispose();
  });

  it("disposes every process it owns, and forgets them", async () => {
    const { pool: services, children } = pool();
    services.forWorkspace(ROOT);
    services.forWorkspace("/tmp/another-workspace");

    await services.dispose();

    assert.deepEqual(
      children.map((created) => created.stdinEnded),
      [true, true],
    );
    assert.deepEqual([...services.roots], []);
  });

  it("closes one workspace without touching the other", async () => {
    const { pool: services, children } = pool();
    const kept = services.forWorkspace(ROOT);
    services.forWorkspace("/tmp/another-workspace");

    await services.closeWorkspace("/tmp/another-workspace");

    assert.equal(kept.disposed, false);
    assert.deepEqual(
      children.map((created) => created.stdinEnded),
      [false, true],
    );
    assert.deepEqual([...services.roots], [ROOT]);
    await services.dispose();
  });

  it("disposes the spent process it replaces rather than dropping it", async () => {
    // `failed` covers two shapes, and only one of them owns nothing. A child that *exited* is
    // finished, but `child.on('error')` also fires for a fault raised **after** a successful
    // spawn -- a `kill` the operating system refused, say -- and that child is still running. The
    // pool used to overwrite the map entry and leave it referenced by nothing at all: no later
    // `dispose()` can reach it, which is precisely the orphan the one-process-per-workspace
    // invariant exists to prevent.
    const { pool: services, children } = pool();

    const first = services.forWorkspace(ROOT);
    const negotiation = first.start();
    const child = children[0];
    assert.ok(child !== undefined);
    child.acceptHandshake();
    await negotiation;

    // A fault about the process itself, with the process still very much alive.
    child.fail(new Error("kill EPERM"));
    assert.equal(first.failed, true);
    assert.equal(first.disposed, false, "nobody disposed it, which is the whole case");
    assert.equal(child.stdinEnded, false, "the child is still running before the replacement");

    const second = services.forWorkspace(ROOT);
    await Promise.resolve();

    assert.notEqual(second, first);
    assert.equal(children.length, 2);
    assert.equal(first.disposed, true, "the replaced process was dropped without being stopped");
    assert.equal(child.stdinEnded, true, "the orphan was never asked to shut down");
    await services.dispose();
  });

  it("waits for the process it replaced, so a closing window leaves no orphan", async () => {
    // `forWorkspace` is synchronous by contract, so the child it replaces is disposed without being
    // awaited -- and the `set()` that follows was the only other reference to it. `dispose()`
    // snapshots the map, so it could never reach that in-flight shutdown: the extension host could
    // exit while a child that had raised `'error'` after a successful spawn was still working
    // through stdin-close, its grace period, `SIGKILL` and a second grace period, and that child is
    // then parentless. The pool remembers the disposal until it settles instead.
    const { pool: services, children } = pool({ shutdownGraceMs: 200 });

    const first = services.forWorkspace(ROOT);
    const negotiation = first.start();
    const replaced = children[0];
    assert.ok(replaced !== undefined);
    replaced.acceptHandshake();
    await negotiation;
    // The child of the one case where the replaced process is still running: an `'error'` raised
    // after a successful spawn, by a child that does not stop when its input closes.
    replaced.exitsOnStdinEnd = false;
    replaced.fail(new Error("kill EPERM"));

    services.forWorkspace(ROOT);
    assert.equal(children.length, 2);
    assert.equal(replaced.kills, 0, "the replacement's shutdown had not finished yet");

    await services.dispose();

    assert.equal(
      replaced.kills,
      1,
      "the window's teardown resolved while a replaced child was still being stopped",
    );
  });

  it("replaces a process that stopped answering, so Refresh can recover it", async () => {
    // A request that expired leaves a child that is alive and mute: neither disposed nor exited, so
    // the pool used to hand the same one back for the rest of the window's life and every later
    // read waited out the whole deadline again -- two per refresh, per workspace, with no recovery
    // short of reloading the window. The manager records the timeout, which is what lets the next
    // ask replace the child.
    const { pool: services, children } = pool({ requestTimeoutMs: 20 });

    const first = services.forWorkspace(ROOT);
    const negotiation = first.start();
    const hung = children[0];
    assert.ok(hung !== undefined);
    hung.acceptHandshake();
    await negotiation;

    await rejects(first.call("workspace.show"), ServiceUnresponsiveError);
    assert.equal(first.failed, true, "a service that let a request expire is not answering");

    const second = services.forWorkspace(ROOT);

    assert.notEqual(second, first, "the hung process was handed back to the next reader");
    assert.equal(children.length, 2);
    await services.dispose();
  });

  it("refuses to start anything once its teardown has begun", async () => {
    // The other route to the same orphan, and the one no process-level flag could close. A view
    // loop `await`s one read per method per workspace -- seconds of real work -- while
    // `Workbench.dispose()` waits out every child's shutdown grace. A read still in flight inside
    // that window used to call `forWorkspace`, find the map the teardown had already snapshotted
    // and cleared, and spawn a fresh service into it: a child behind the teardown, for a folder
    // this window may no longer even hold. The views turn the throw into a stated failure, which
    // is the same door a machine with no service executable already uses.
    const { pool: services, children } = pool();
    services.forWorkspace(ROOT);
    const child = children[0];
    assert.ok(child !== undefined);
    // A child that does not exit when its input closes: the teardown then has to wait, which is
    // the window the race lives in.
    child.exitsOnStdinEnd = false;

    const teardown = services.dispose();

    assert.equal(services.closed, true);
    assert.throws(
      () => services.forWorkspace("/tmp/another-workspace"),
      ServiceDisposedError,
      "the pool spawned a service into a teardown already in flight",
    );
    assert.equal(children.length, 1, "a child was spawned behind the teardown that owns nothing");

    child.close(0, null);
    await teardown;

    assert.deepEqual([...services.roots], []);
    assert.throws(() => services.forWorkspace(ROOT), ServiceDisposedError);
  });

  it("spawns a new process for a workspace that was closed and reopened", async () => {
    const { pool: services, children } = pool();
    const first = services.forWorkspace(ROOT);
    await services.closeWorkspace(ROOT);

    const second = services.forWorkspace(ROOT);

    assert.notEqual(first, second);
    assert.equal(children.length, 2, "a disposed process is never handed out again");
    await services.dispose();
  });
});

describe("what the process manager is allowed to import", () => {
  it("names node:child_process and never vscode", () => {
    // The manager is the one module in this plan that legitimately owns a child process, and it
    // still may not name the editor API: the unit tier is plain Mocha under Node, where a compiled
    // `require("vscode")` throws `MODULE_NOT_FOUND`. The output channel arrives as a `Notifier`.
    const source = fs.readFileSync(
      path.join(packageRoot(), "src", "service", "process.ts"),
      "utf8",
    );

    assert.deepEqual(vsCodeImports(source), []);
    assert.ok(moduleSpecifiers(source).includes("node:child_process"), moduleSpecifiers(source).join(", "));
  });
});
