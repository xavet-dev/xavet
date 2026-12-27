/**
 * Owning the `xavet-service` process for one workspace (M2Db-2, Task 3).
 *
 * `resolve.ts` answered "what may be executed?". This module answers "what happens to it once it
 * is running?", which in a long-lived editor session is a different and less forgiving question: a
 * child that outlives the window it belonged to is a leak the user cannot see, and a request that
 * waits forever on a process that died is a view that never loads and never says why.
 *
 * Six decisions, each of them a place where the obvious implementation gives something up.
 *
 * **The deadline is composed, not re-implemented.** `client.ts` already arms a request deadline by
 * default ({@link DEFAULT_REQUEST_TIMEOUT_MS}) and treats `0` -- or any non-positive or non-finite
 * value -- as "wait forever". So this manager adds no timer of its own: it lets the client's fire,
 * translates it into {@link ServiceUnresponsiveError}, and **refuses at construction** to be handed
 * a value that would disable it. A second timeout would be a second answer to a question the
 * contract's client already answers, and the two would drift.
 *
 * **Every fault is typed, and none of them is a hang.** A spawn that failed, a handshake that was
 * refused, a process that exited, a deadline that expired and a call after disposal are five
 * different sentences a user can act on; a promise that never settles is none of them. A `ok: false`
 * `Result` and an `error` frame are *not* faults of this layer and are passed through untouched --
 * the first is the assessment answering, the second is the contract answering.
 *
 * **Shutdown is the contract's own: close stdin.** The reference server ends on EOF with exit code
 * 0 and no signal, which the M2Db-1 e2e suite pins. A signal is the fallback after a grace period,
 * for a child that ignores its input -- and it is a fallback rather than the policy, because killing
 * a process that was about to flush its audit trail is how a shutdown loses data.
 *
 * **The child is a port, not a `ChildProcess`.** {@link SpawnedProcess} names only what this module
 * uses, so the whole manager is exercised in the plain-Node unit tier with no process at all, and
 * the two claims that genuinely need one -- "no orphan" being a statement about the operating
 * system's process table -- run against a real child through {@link spawnLocalService}.
 *
 * **The child's working directory is pinned, and it is a security property.** A spawn with no
 * options inherits the extension host's working directory, which is the *opened folder* whenever
 * VS Code was launched as `code .` -- and for `python -m`, CPython puts that directory on
 * `sys.path` **ahead of `PYTHONPATH`**. An assessment workspace holds content derived from the
 * system under assessment, so an inherited cwd would let a workspace file named
 * `tools/assessment/workbench/protocol/server.py` be executed in place of the real module: exactly
 * the guarantee `resolve.ts` exists to make, handed back one layer below it. Every spawn therefore
 * runs in {@link SERVICE_WORKING_DIRECTORY} instead. See {@link serviceSpawnEnvironment}.
 *
 * **`node:child_process`, never `vscode`.** The output channel arrives as a {@link Notifier}, the
 * same `(level, message) => void` shape `resolve.ts`'s notices are written for. `extension.ts` is
 * the only module in this package that may name the editor API; a `require("vscode")` compiled into
 * this tier throws `MODULE_NOT_FOUND` under plain Mocha, so the rule is enforced by the suite that
 * would stop running.
 */

import { ChildProcessWithoutNullStreams, spawn } from "node:child_process";
import { StringDecoder } from "node:string_decoder";

import {
  DEFAULT_REQUEST_TIMEOUT_MS,
  FrameTransport,
  HandshakeParams,
  ProtocolClient,
  RequestTimeoutError,
  TransportClosedError,
  UncorrelatedFault,
} from "../protocol/client";
import { JsonObject } from "../protocol/framing";
import { PYTHON_PATH_SETTING, SERVER_MODULE, ServiceCommand } from "./resolve";

/** How a message is meant to be read, in the vocabulary `extension.ts` maps to VS Code's. */
export type NoticeLevel = "info" | "warning" | "error";

/**
 * Where everything this module has to say goes.
 *
 * Deliberately not a `vscode.OutputChannel`: `extension.ts` adapts one, and this module stays
 * loadable in a tier where the editor's runtime does not exist. The shape matches the `Notifier`
 * port of the plan's port table and the level of `resolve.ts`'s `ResolutionNotice`.
 */
export type Notifier = (level: NoticeLevel, message: string) => void;

/** One of the child's output streams -- everything this module needs from a readable pipe. */
export interface ProcessOutput {
  onData(listener: (chunk: Buffer) => void): void;
}

/**
 * The child's stdin.
 *
 * `onError` is not optional politeness: a write to a process that has already exited raises `EPIPE`
 * as an `'error'` event, and an unhandled `'error'` on a stream takes the whole extension host down
 * -- reporting a service that died as a crash of the editor.
 */
export interface ProcessInput {
  write(bytes: Uint8Array): void;
  end(): void;
  onError(listener: (error: Error) => void): void;
}

/** The part of a child process this manager uses, and the whole of what a test has to provide. */
export interface SpawnedProcess {
  readonly pid: number | undefined;
  readonly stdin: ProcessInput;
  readonly stdout: ProcessOutput;
  readonly stderr: ProcessOutput;
  /** A fault *about the process itself* -- most often a spawn that never happened. */
  onError(listener: (error: Error) => void): void;
  /** The process ended; `code` and `signal` are exclusive, as they are on the event itself. */
  onClose(listener: (code: number | null, signal: string | null) => void): void;
  /** Last resort, after the polite shutdown has had its grace period. */
  kill(): void;
}

/**
 * Where a service child runs and what it runs with; never inherited implicitly.
 *
 * Both halves are the point. `cwd`, because an inherited one is workspace-controlled and is on
 * `sys.path` (see {@link serviceSpawnEnvironment}); `env`, because passing one is the only way to
 * add a variable to a child that otherwise inherits `process.env` wholesale.
 */
export interface SpawnEnvironment {
  /** The child's working directory. Always {@link SERVICE_WORKING_DIRECTORY} in the shipping path. */
  readonly cwd: string;
  /** The child's complete environment, `process.env` plus whatever the branch needs. */
  readonly env: NodeJS.ProcessEnv;
}

/** Starts one process. The only place a real `child_process.spawn` is reachable from. */
export type SpawnPort = (
  command: string,
  args: readonly string[],
  environment: SpawnEnvironment,
) => SpawnedProcess;

/**
 * The directory every service child runs in: the one holding this extension's own compiled code.
 *
 * Not `process.cwd()`, which is the *opened folder* whenever the editor was launched as `code .`;
 * not `os.homedir()`, which is the opened folder whenever somebody opens their home directory; and
 * not `os.tmpdir()`, which every account on the machine can write into. `__dirname` is inside the
 * extension's installation, which nothing an assessment workspace contains can reach -- and it
 * exists by construction, because this module was loaded from it.
 *
 * It also decides what a *relative* `xavet.servicePath` resolves against -- on POSIX, where the
 * child `chdir`s before it `exec`s, so the program name is looked up from here. On win32 libuv
 * resolves the program against the *parent's* working directory and ignores `options.cwd`, so a
 * relative value there is judged against the extension host's folder however this is set. Neither
 * platform makes a relative value meaningful: it is a user-level, `machine`-scoped setting, the
 * only honest answer was never "whatever folder the window happens to hold", and an absolute path
 * is what the setting's description asks for.
 */
export const SERVICE_WORKING_DIRECTORY = __dirname;

/**
 * The working directory and environment one resolved command is spawned with.
 *
 * **The cwd pin is the security-relevant half.** `python -m <module>` prepends the process's
 * working directory to `sys.path`, *ahead of* `PYTHONPATH`, so a child that inherited the extension
 * host's cwd would import `tools/assessment/workbench/protocol/server.py` out of the opened folder
 * in preference to the installed one. An assessment workspace is SUT-derived, and
 * `resolve.ts` refuses to let one name the executable; inheriting the cwd let one supply the code
 * anyway. Measured, not assumed: with a poisoned tree in the working directory and the repository
 * root on `PYTHONPATH`, the poisoned module is what ran.
 *
 * `PYTHONSAFEPATH=1` is the second layer, and it is set for the interpreter branch only, because
 * that is the only branch whose `sys.path[0]` is the working directory at all -- a console script's
 * is its own `bin` directory. Every Python that `requires-python = ">=3.11"` admits knows the
 * variable, which arrived in 3.11. The cwd pin is still what holds the guarantee: the setting can
 * name any interpreter, nothing here asks for its version, and an older one **ignores** the
 * variable. Measured on CPython 3.9, which also rejects the equivalent `-P` flag outright with
 * `Unknown option: -P` -- which is why the flag is not used.
 *
 * **Nothing is added to `PYTHONPATH`, and that is a decision rather than an omission.** The base
 * environment is carried through untouched, so the interpreter branch resolves `tools` out of the
 * interpreter's *own* environment and out of nothing else -- there is no directory this extension
 * could add that would not be either a workspace (which must not supply code) or a path the user
 * never named. A checkout that was never installed is therefore not importable, and `resolve.ts`
 * and the `xavet.pythonPath` description say so; {@link exitGuidance} is what says it again at the
 * moment the child exits 1 with a `ModuleNotFoundError`.
 */
export function serviceSpawnEnvironment(
  command: ServiceCommand,
  base: NodeJS.ProcessEnv = process.env,
): SpawnEnvironment {
  const env: NodeJS.ProcessEnv = { ...base };
  if (command.source === "python-module") {
    env["PYTHONSAFEPATH"] = "1";
  }
  return { cwd: SERVICE_WORKING_DIRECTORY, env };
}

/**
 * How long a child gets to exit on its own after its stdin closes, before it is signalled.
 *
 * Long enough for a service finishing a write it had already started; short enough that closing a
 * window does not feel wedged.
 */
export const DEFAULT_SHUTDOWN_GRACE_MS = 5_000;

/**
 * How much of one unterminated stderr line is held before it is reported and the rest discarded.
 *
 * stderr is line-oriented and unframed, so nothing in it bounds itself the way stdout is bounded by
 * `MAX_FRAME_BYTES`: a child writing without ever writing a newline -- a malfunctioning one, or one
 * spewing a progress bar built from `\r` -- would otherwise grow this buffer for as long as it ran.
 * Generous for a log line and a traceback, because the cap is a guard against a broken child rather
 * than a formatting rule for a working one.
 */
export const MAX_STDERR_LINE_CHARS = 64 * 1024;

/** What this client calls itself in the handshake. Diagnostics only, on both sides. */
export const CLIENT_IDENTITY: HandshakeParams = Object.freeze({
  client: "xavet-vscode",
  client_version: "0.1.0",
});

/** Everything this manager can fail with. Never raised for an answer the contract gave. */
export class ServiceProcessError extends Error {
  /** The lower-level fault this one explains, when there is one. */
  readonly reason: Error | null;

  constructor(message: string, reason: Error | null = null) {
    super(message);
    this.name = new.target.name;
    this.reason = reason;
  }
}

/** The process could not be started at all -- a missing executable, most often. */
export class ServiceSpawnError extends ServiceProcessError {}

/**
 * The session was never negotiated: the handshake was refused, malformed, or never answered.
 *
 * A service whose handshake failed is disposed before this is raised, so the fault and the orphan
 * cannot both be true.
 */
export class ServiceHandshakeError extends ServiceProcessError {}

/**
 * The one failure this layer can explain better than the exit code can, and the only one.
 *
 * The interpreter branch spawns `<python> -m <module>`, and the extension adds nothing to
 * `PYTHONPATH` and runs the child outside every workspace (see {@link serviceSpawnEnvironment}), so
 * an interpreter whose environment cannot import the distribution fails the only way CPython has of
 * failing that: it prints a `ModuleNotFoundError` on stderr and exits **1**. Left alone, the user
 * reads "exited unexpectedly with code 1" about a setting whose description told them an
 * interpreter was enough, and the actual reason is a line in an output channel they have no reason
 * to open. So the sentence naming the fix travels with the failure.
 *
 * Only for a non-zero *code* on that branch: a signal is not an import failure, and code 0 is not a
 * failure at all. Anything else keeps the bare exit sentence, because guessing at a reason the
 * process manager does not have is worse than not offering one.
 */
export function exitGuidance(
  command: ServiceCommand,
  code: number | null,
  signal: string | null,
): string | null {
  if (command.source !== "python-module" || signal !== null || code === null || code === 0) {
    return null;
  }
  return (
    ` ${PYTHON_PATH_SETTING} runs \`-m ${SERVER_MODULE}\` with that interpreter and adds nothing ` +
    "to PYTHONPATH, so the interpreter's own environment has to be able to import the " +
    "distribution: run `python -m pip install .` (or `-e .`) from the repository root with that " +
    "interpreter, or point xavet.servicePath at the xavet-service script instead. If the child " +
    "reported a ModuleNotFoundError, that is what happened; its own output is in the XAVET " +
    "Assessor Workbench output channel."
  );
}

/** The process ended when nobody asked it to. Exactly one of `code` and `signal` is set. */
export class ServiceExitError extends ServiceProcessError {
  readonly code: number | null;
  readonly signal: string | null;

  constructor(
    code: number | null,
    signal: string | null,
    reason: Error | null = null,
    guidance: string | null = null,
  ) {
    super(
      (signal === null
        ? `the XAVET service exited unexpectedly with code ${String(code)}`
        : `the XAVET service was terminated unexpectedly by ${signal}`) + (guidance ?? ""),
      reason,
    );
    this.code = code;
    this.signal = signal;
  }
}

/** A request outlived the client's deadline: the process is alive and is not answering. */
export class ServiceUnresponsiveError extends ServiceProcessError {
  readonly method: string;
  readonly timeoutMs: number;

  constructor(method: string, timeoutMs: number, reason: RequestTimeoutError) {
    super(
      `the XAVET service did not answer ${JSON.stringify(method)} within ${String(timeoutMs)}ms; ` +
        "the process is running but not responding -- reload the window to start a new session",
      reason,
    );
    this.method = method;
    this.timeoutMs = timeoutMs;
  }
}

/** A call arrived after the service was disposed. There is no session to make it on. */
export class ServiceDisposedError extends ServiceProcessError {}

/** What one workspace's service process is built from. */
export interface ServiceProcessOptions {
  /**
   * The workspace this process serves -- absolute and already resolved.
   *
   * Protocol §3.2 resolves nothing on the client's behalf, so the value handed in here is the value
   * that reaches the server. Resolving it is `extension.ts`'s obligation (Task 4); carrying it is
   * this module's, and it is carried on *every* call so no view can forget it.
   */
  readonly root: string;
  /** What `resolve.ts` decided may be executed. */
  readonly command: ServiceCommand;
  /** Where stderr, uncorrelated faults and typed failures are reported. */
  readonly notify: Notifier;
  /** Defaults to {@link spawnLocalService}; a test hands in a child it drives itself. */
  readonly spawn?: SpawnPort;
  /** What this client calls itself in the handshake. */
  readonly identity?: HandshakeParams;
  /**
   * The request deadline, in milliseconds. Defaults to the client's own
   * {@link DEFAULT_REQUEST_TIMEOUT_MS}; a non-positive or non-finite value is **refused**, because
   * `client.ts` reads one as "wait forever" and this manager exists to rule that out.
   */
  readonly requestTimeoutMs?: number;
  /** How long the child gets to exit on its own after EOF. Defaults to
   * {@link DEFAULT_SHUTDOWN_GRACE_MS}. */
  readonly shutdownGraceMs?: number;
}

/**
 * The real spawner: the only place `child_process` is called.
 *
 * `cwd` and `env` are passed explicitly rather than inherited; {@link serviceSpawnEnvironment} owns
 * what they are and why.
 */
export const spawnLocalService: SpawnPort = (command, args, environment) =>
  adopt(spawn(command, [...args], { cwd: environment.cwd, env: environment.env }));

/** Wrap a Node child in the narrow port this module is written against. */
function adopt(child: ChildProcessWithoutNullStreams): SpawnedProcess {
  return {
    get pid(): number | undefined {
      return child.pid;
    },
    stdin: {
      write: (bytes: Uint8Array): void => void child.stdin.write(Buffer.from(bytes)),
      end: (): void => void child.stdin.end(),
      onError: (listener: (error: Error) => void): void => void child.stdin.on("error", listener),
    },
    stdout: { onData: (listener): void => void child.stdout.on("data", listener) },
    stderr: { onData: (listener): void => void child.stderr.on("data", listener) },
    onError: (listener): void => void child.on("error", listener),
    onClose: (listener): void => void child.on("close", listener),
    // `SIGKILL` rather than `SIGTERM`: the polite shutdown -- closing stdin, which is the
    // contract's own -- has already been tried and its grace period has already elapsed, so what
    // is left is a child that is not listening, and asking it politely a second time only delays
    // the point at which the editor can honestly say the process is gone.
    kill: (): void => void child.kill("SIGKILL"),
  };
}

/** A promise plus the two functions that settle it. */
interface Deferred<T> {
  readonly promise: Promise<T>;
  resolve(value: T): void;
  reject(reason: Error): void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((settle, fail) => {
    resolve = settle;
    reject = fail;
  });
  return { promise, resolve, reject };
}

/** Whatever was thrown, as an `Error`. */
function asError(cause: unknown): Error {
  return cause instanceof Error ? cause : new Error(String(cause));
}

/**
 * Whatever was thrown, as a sentence -- the one spelling of that rule in this package.
 *
 * `catch (cause: unknown)` is the only shape `useUnknownInCatchVariables` allows, and every layer
 * that reports a failure has to turn that `unknown` into something a user can read. Written per
 * site it was five expressions with four different names; written here it is one, in the module
 * every notifying layer already imports for {@link Notifier}.
 */
export function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/**
 * One `xavet-service` process and the session running over it.
 *
 * Spawned by the constructor and negotiated by {@link start}, which is deliberately two steps: a
 * caller that has to dispose a service whose handshake never completed needs something to dispose.
 */
export class ServiceProcess {
  /** The workspace this process serves, as it is sent on the wire. */
  readonly root: string;
  /** The deadline every request on this session is bounded by. Always positive. */
  readonly requestTimeoutMs: number;

  private readonly child: SpawnedProcess;
  /** What was spawned, kept so a failure can be explained in terms of the branch that named it. */
  private readonly command: ServiceCommand;
  private readonly client: ProtocolClient;
  private readonly notify: Notifier;
  private readonly identity: HandshakeParams;
  private readonly shutdownGraceMs: number;
  private readonly exited = deferred<void>();
  private readonly fault = deferred<never>();
  private readonly stderrDecoder = new StringDecoder("utf8");

  private stderrBuffer = "";
  /** Set while the rest of an over-long stderr line is being discarded. See {@link drainStderr}. */
  private truncatingStderr = false;
  private negotiation: Promise<readonly string[]> | null = null;
  private disposal: Promise<void> | null = null;
  /**
   * Set *before* the shutdown sequence runs, which `disposal` cannot be.
   *
   * `dispose()` assigns `this.disposal ??= this.shutDown()`, so `disposal` is still `null` for the
   * whole synchronous prologue of `shutDown()` -- including the `child.stdin.end()` that asks the
   * service to stop. A close observed in that window would read as unexpected and raise a
   * `ServiceExitError` on a perfectly clean teardown. A real child never closes synchronously, so
   * today that is only reachable from a test double; a flag costs one line and removes the
   * dependency on ordering entirely.
   */
  private shuttingDown = false;
  private failure: ServiceProcessError | null = null;
  private exit: { code: number | null; signal: string | null } | null = null;
  private killed = false;

  constructor(options: ServiceProcessOptions) {
    const deadline = options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    if (!Number.isFinite(deadline) || deadline <= 0) {
      throw new RangeError(
        `requestTimeoutMs must be a positive finite number of milliseconds, not ` +
          `${String(deadline)}: the protocol client reads a non-positive value as "wait forever", ` +
          "and a request that can never expire is the silent hang this manager exists to prevent",
      );
    }

    this.root = options.root;
    this.command = options.command;
    this.requestTimeoutMs = deadline;
    this.notify = options.notify;
    this.identity = options.identity ?? CLIENT_IDENTITY;
    this.shutdownGraceMs = options.shutdownGraceMs ?? DEFAULT_SHUTDOWN_GRACE_MS;

    // Nothing may be waiting on this when it rejects -- `start()` races it only while a handshake is
    // outstanding -- and an unhandled rejection would take the host down over a fault that was
    // already reported through `notify`.
    this.fault.promise.catch(() => undefined);

    const spawnProcess = options.spawn ?? spawnLocalService;
    // The environment is computed here rather than inside `spawnLocalService`, so that the pin a
    // test asserts is the pin the shipping spawner is handed rather than a second copy of the rule.
    this.child = spawnProcess(
      options.command.command,
      options.command.args,
      serviceSpawnEnvironment(options.command),
    );

    const transport: FrameTransport = {
      send: (frame: Uint8Array): void => this.child.stdin.write(frame),
    };
    this.client = new ProtocolClient(transport, {
      log: (message: string): void => this.notify("warning", message.trimEnd()),
      onUncorrelated: (uncorrelated: UncorrelatedFault): void =>
        this.notify("warning", uncorrelated.message),
      identity: this.identity,
      requestTimeoutMs: this.requestTimeoutMs,
    });

    this.child.stdout.onData((chunk: Buffer): void => this.client.receive(chunk));
    this.child.stderr.onData((chunk: Buffer): void => this.drainStderr(chunk));
    this.child.stdin.onError((cause: Error): void => {
      // A write that raised means the request it carried never arrived. The session is already
      // ending -- or already over -- and the close handler below is what says so; this is a note.
      this.notify("warning", `writing to the XAVET service failed: ${cause.message}`);
    });
    this.child.onError((cause: Error): void => this.onProcessFault(cause));
    this.child.onClose((code: number | null, signal: string | null): void =>
      this.onProcessClose(code, signal),
    );
  }

  /** The child's process id, or `undefined` if it never started. */
  get pid(): number | undefined {
    return this.child.pid;
  }

  /** Whether this service has been disposed -- by its owner, or by a handshake that failed. */
  get disposed(): boolean {
    return this.disposal !== null;
  }

  /**
   * Whether this service is spent: every later call rejects, whatever the caller does.
   *
   * A recorded failure or a child that has ended is a one-way door. {@link call} throws the
   * recorded failure before it reaches the transport, so a spent process answers nothing for the
   * rest of its life -- which is why the pool must not hand one back. It is a *separate* question
   * from {@link disposed}: a child that segfaults or is OOM-killed after a successful handshake
   * records its exit and is never disposed by anybody, and that is the likeliest real service
   * fault there is.
   */
  get failed(): boolean {
    return this.failure !== null || this.exit !== null;
  }

  /** Whether anything ever had to signal the child. A clean shutdown never does. */
  get wasKilled(): boolean {
    return this.killed;
  }

  /** The capability list the server advertised, empty before the handshake. */
  get capabilities(): readonly string[] {
    return this.client.capabilities;
  }

  /**
   * Whether the server advertised `method`.
   *
   * Membership in the advertised list and nothing else: extensibility rules 4 and 5 make capability
   * discovery the only authority, and `serverVersion` gates nothing.
   */
  supports(method: string): boolean {
    return this.client.supports(method);
  }

  /**
   * Negotiate the session, once, and resolve with the capability list.
   *
   * A failure here disposes the child before it rejects, so "the handshake failed" and "a process
   * is still running" can never both be true.
   */
  start(): Promise<readonly string[]> {
    this.negotiation ??= this.negotiate();
    return this.negotiation;
  }

  /**
   * Call one advertised method for this workspace and resolve with its `result` verbatim.
   *
   * `root` is this service's own and is applied last, so no caller can describe a workspace other
   * than the one this process was opened for. A resolved promise carrying `ok: false` is the normal
   * outcome of an assessment that refused; only a fault of the transport, the process or the
   * contract rejects.
   */
  async call(method: string, params: JsonObject = {}): Promise<JsonObject> {
    if (this.disposed) {
      throw new ServiceDisposedError(
        `${JSON.stringify(method)} was refused locally: this service has been disposed`,
        this.failure,
      );
    }
    if (this.failure !== null) {
      throw this.failure;
    }
    await this.start();
    try {
      return await this.client.call(method, { ...params, root: this.root });
    } catch (cause: unknown) {
      throw this.translate(method, cause);
    }
  }

  /**
   * End the session and the process, and report only once however often this is called.
   *
   * Stdin first, which is the contract's shutdown; a signal only after the grace period, for a
   * child that is not reading it.
   */
  dispose(): Promise<void> {
    this.shuttingDown = true;
    this.disposal ??= this.shutDown();
    return this.disposal;
  }

  /** The handshake itself, and what a failed one costs. */
  private async negotiate(): Promise<readonly string[]> {
    if (this.failure !== null) {
      throw this.failure;
    }
    const handshake = this.client.initialize(this.identity);
    // The race below may settle on the fault instead, leaving this rejection with nobody waiting.
    handshake.catch(() => undefined);
    try {
      const result = await Promise.race([handshake, this.fault.promise]);
      return result.methods;
    } catch (cause: unknown) {
      const reason = asError(cause);
      const failure = new ServiceHandshakeError(
        `the XAVET service did not negotiate a session: ${reason.message}`,
        reason,
      );
      this.failure ??= failure;
      this.notify("error", failure.message);
      await this.dispose();
      throw failure;
    }
  }

  /** Turn a client-level fault into this layer's vocabulary, or leave it alone. */
  private translate(method: string, cause: unknown): unknown {
    if (cause instanceof RequestTimeoutError) {
      const unresponsive = new ServiceUnresponsiveError(method, this.requestTimeoutMs, cause);
      // Recorded, and that is what makes the pool's advertised recovery real. A service that let a
      // request expire is alive but not answering: without a recorded failure it is neither
      // `disposed` nor `failed`, so `ServiceProcessPool.forWorkspace` hands the same hung child
      // back for the rest of the window's life and every later read waits out the whole deadline
      // again -- two of them per refresh, per workspace, with `xavet.refresh` queueing more behind
      // them and only a window reload to recover. Marking it spent lets the next ask replace it.
      this.failure ??= unresponsive;
      this.notify("error", unresponsive.message);
      return unresponsive;
    }
    if (cause instanceof TransportClosedError) {
      // The stream ended under the request. Whichever way it ended, the close handler has already
      // decided what to call it -- and named it once, to the user.
      return this.failure ?? new ServiceExitError(null, null, cause);
    }
    // A `ProtocolError` is the contract refusing, and a `MethodUnavailableError` is this client
    // refusing on the contract's behalf. Neither is a fault of the process, and dressing either as
    // one would hide the code the caller has to read.
    return cause;
  }

  /** A fault about the process itself: it never started, most often. */
  private onProcessFault(cause: Error): void {
    const failure = new ServiceSpawnError(
      `the XAVET service could not be started: ${cause.message}`,
      cause,
    );
    this.failure ??= failure;
    this.notify("error", failure.message);
    // Unblocks a handshake that would otherwise wait out its whole deadline for a process that
    // does not exist.
    this.fault.reject(this.failure);
    // Only when there is no child to wait for. `exited` means "the operating system is done with
    // this process", and the shutdown sequence reads it to decide whether it still has to signal:
    // resolving it for an `'error'` raised *after* a successful spawn -- a `kill` that was refused,
    // say -- would make `waitForExit` answer at once, skip both grace periods and the `SIGKILL`
    // between them, and let `dispose()` resolve over a child that is still running. A spawn that
    // never happened has no pid and nothing left to wait for, and a `'close'` after a failed spawn
    // is not something the runtime guarantees, so that case is settled here rather than left to one.
    if (this.child.pid === undefined) {
      this.exited.resolve();
    }
  }

  /** The process ended. Whether that was expected decides what it is called. */
  private onProcessClose(code: number | null, signal: string | null): void {
    if (this.exit !== null) {
      return;
    }
    this.exit = { code, signal };
    this.flushStderr();
    // `shuttingDown` is the whole of "this process is ending because its owner said so": an exit
    // the owner asked for is not a fault to report.
    if (!this.shuttingDown) {
      const failure = new ServiceExitError(
        code,
        signal,
        null,
        exitGuidance(this.command, code, signal),
      );
      this.failure ??= failure;
      this.notify("error", failure.message);
      this.fault.reject(this.failure);
    }
    // After the failure is recorded, so a request rejecting on the closed transport is translated
    // into the exit that caused it rather than into a bare transport fault.
    this.client.end();
    this.exited.resolve();
  }

  /** Report the child's stderr, a whole line at a time. */
  private drainStderr(chunk: Buffer): void {
    // A decoder rather than `chunk.toString()`: a pipe splits on byte boundaries, so a multi-byte
    // character can arrive in two reads and a per-chunk decode would report two replacements where
    // the service wrote one letter.
    this.stderrBuffer += this.stderrDecoder.write(chunk);
    const lines = this.stderrBuffer.split("\n");
    this.stderrBuffer = lines.pop() ?? "";
    for (const line of lines) {
      this.reportStderrLine(line);
    }
    if (this.stderrBuffer.length > MAX_STDERR_LINE_CHARS) {
      // The head of the line is reported rather than dropped -- it is where a traceback says what
      // went wrong -- and the buffer is released instead of growing until the child happens to stop.
      this.notify(
        "info",
        `${this.stderrBuffer.slice(0, MAX_STDERR_LINE_CHARS)} [truncated: the XAVET service wrote ` +
          `more than ${String(MAX_STDERR_LINE_CHARS)} characters with no newline]`,
      );
      this.stderrBuffer = "";
      this.truncatingStderr = true;
    }
  }

  /**
   * One finished stderr line, unless it is the tail of one already reported as truncated.
   *
   * Dropping that tail is what makes the cap a cap: reporting it would put the rest of the over-long
   * line back into the channel, one chunk-sized piece at a time.
   */
  private reportStderrLine(line: string): void {
    if (this.truncatingStderr) {
      this.truncatingStderr = false;
      return;
    }
    this.notify("info", line.replace(/\r$/, ""));
  }

  /** Report whatever stderr had written without a terminator. */
  private flushStderr(): void {
    const remainder = this.stderrBuffer + this.stderrDecoder.end();
    this.stderrBuffer = "";
    if (remainder.length > 0 && !this.truncatingStderr) {
      this.notify("info", remainder.replace(/\r$/, ""));
    }
    this.truncatingStderr = false;
  }

  /** The shutdown sequence, run exactly once. */
  private async shutDown(): Promise<void> {
    if (this.exit === null) {
      try {
        this.child.stdin.end();
      } catch (cause: unknown) {
        this.notify("warning", `closing the XAVET service's input failed: ${messageOf(cause)}`);
      }
    }
    if (this.exit === null && !(await this.waitForExit(this.shutdownGraceMs))) {
      this.killed = true;
      try {
        this.child.kill();
      } catch (cause: unknown) {
        this.notify("warning", `signalling the XAVET service failed: ${messageOf(cause)}`);
      }
      await this.waitForExit(this.shutdownGraceMs);
    }
    if (this.exit === null) {
      // It would not go. Every request in flight is told, rather than left waiting on a process
      // this manager has stopped watching.
      this.client.end();
    }
    this.flushStderr();
  }

  /** Whether the child exited within `graceMs`. */
  private async waitForExit(graceMs: number): Promise<boolean> {
    let timer: ReturnType<typeof setTimeout> | null = null;
    const expiry = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, graceMs);
      timer.unref();
    });
    try {
      await Promise.race([this.exited.promise, expiry]);
    } finally {
      if (timer !== null) {
        clearTimeout(timer);
      }
    }
    return this.exit !== null;
  }
}

/** What every service in a pool shares; the root is the pool's key rather than an option. */
export type ServiceProcessPoolOptions = Omit<ServiceProcessOptions, "root">;

/**
 * Exactly one service process per workspace root, disposed with the workspace.
 *
 * The invariant is worth a type of its own rather than a convention at the call sites: a second
 * process for a workspace already open is two sessions holding the same lock-bearing tree, and
 * a process nobody remembers is a process nobody disposes.
 */
export class ServiceProcessPool {
  private readonly options: ServiceProcessPoolOptions;
  private readonly processes = new Map<string, ServiceProcess>();
  /**
   * The disposals of processes this pool has replaced, still running.
   *
   * {@link forWorkspace} is synchronous by contract, so the child it replaces is disposed without
   * being awaited -- and the `set()` that follows removes the only other reference to it. Without
   * this set, {@link dispose} would snapshot a map that no longer mentions that child and the
   * window could exit while its shutdown (stdin, then a grace period, then `SIGKILL`, then another
   * grace period) was still in flight: precisely the orphan this class's invariant is about. Each
   * entry removes itself when it settles, so a long-lived window does not accumulate them.
   */
  private readonly closing = new Set<Promise<void>>();
  /** Set before the first `await` of {@link dispose}; a closed pool never starts anything again. */
  private closed_ = false;

  constructor(options: ServiceProcessPoolOptions) {
    this.options = options;
  }

  /** Whether {@link dispose} has been entered. A closed pool is spent, exactly as a process is. */
  get closed(): boolean {
    return this.closed_;
  }

  /** The roots this pool currently owns a process for. */
  get roots(): readonly string[] {
    return [...this.processes.keys()];
  }

  /**
   * The process ids this pool currently owns, for the children that actually started.
   *
   * Read off the map rather than through {@link forWorkspace}, deliberately: asking for a
   * workspace's service is what *creates* one, so observing "nothing has been spawned yet" through
   * that door would spawn something. This is an observation and cannot start anything.
   */
  get pids(): readonly number[] {
    return [...this.processes.values()]
      .map((service) => service.pid)
      .filter((pid): pid is number => pid !== undefined);
  }

  /**
   * The process for `root`, started on first ask and the same one afterwards.
   *
   * `root` is the key exactly as given: it is already absolute and resolved by the time it reaches
   * here (protocol §3.2 is the client's obligation), and re-resolving it in the pool would make the
   * identity of a workspace depend on which layer asked.
   */
  forWorkspace(root: string): ServiceProcess {
    // The pool is spent once its teardown has begun, and saying so is what keeps a read that was
    // already in flight from spawning a child into a map nothing owns any more. `dispose()`
    // snapshots the map, clears it, and then *waits* -- up to two shutdown grace periods per child
    // -- and a view loop that calls `askMethod` per workspace routinely arrives inside that window.
    // Without this flag it would find the cleared map empty, spawn a fresh service, and insert it
    // behind the teardown that had already taken its snapshot: a child owned by nobody, for a
    // folder the window may no longer even hold. The throw is the same door a machine with no
    // service executable uses, and the views turn it into a stated failure rather than a hang.
    if (this.closed_) {
      throw new ServiceDisposedError(
        `no XAVET service can be started for ${root}: this window's service pool has been closed`,
        null,
      );
    }
    const existing = this.processes.get(root);
    // A disposed *or* spent process is not this workspace's service any more, and handing one back
    // would make a single failure permanent: every later call answers the recorded failure, every
    // view pins to `service-unavailable`, and `xavet.refresh` could never recover -- only a window
    // reload could. Both doors have to be checked, because they are different doors: a handshake
    // that fails disposes its own child, while a child that exits *after* a successful handshake
    // records the exit and is disposed by nobody.
    if (existing !== undefined && !existing.disposed && !existing.failed) {
      return existing;
    }
    // The one being replaced is disposed rather than merely dropped. Usually that is a no-op -- a
    // spent process has most often exited already, and a disposed one is finished by definition --
    // but `failed` is also true when the child raises an `'error'` *after* a successful spawn (a
    // `kill` that was refused, say), and that child is still running. Dropping the map entry would
    // leave it referenced by nothing, which is precisely the orphan this pool's invariant exists to
    // prevent. Not awaited *here* -- this method is synchronous by contract -- but remembered in
    // `closing` until it settles, because a disposal nobody can await is a disposal the window's
    // teardown runs past: `dispose()` snapshots `processes`, and the `set()` below has already
    // taken this child out of it.
    if (existing !== undefined) {
      this.track(existing.dispose());
    }
    const created = new ServiceProcess({ ...this.options, root });
    this.processes.set(root, created);
    return created;
  }

  /** Dispose the process for one workspace, if there is one, and forget it. */
  async closeWorkspace(root: string): Promise<void> {
    const existing = this.processes.get(root);
    if (existing === undefined) {
      return;
    }
    this.processes.delete(root);
    await existing.dispose();
  }

  /**
   * Dispose every process this pool owns, and refuse to start another.
   *
   * One-way, and that is the point: the flag is set *before* the first `await`, so the seconds this
   * spends waiting out each child's shutdown grace are seconds in which {@link forWorkspace} can no
   * longer spawn behind it. A window that wants services after a teardown -- which is every rebuild
   * -- builds a new pool, so "this pool is finished" and "this window is finished" stay separate
   * questions.
   */
  async dispose(): Promise<void> {
    this.closed_ = true;
    const owned = [...this.processes.values()];
    this.processes.clear();
    // The replaced children too, not only the remembered ones: "every process this pool started is
    // gone when this resolves" is the claim, and a child evicted by `forWorkspace` a moment ago is
    // still one of them.
    await Promise.all([...owned.map(async (service) => service.dispose()), ...this.closing]);
  }

  /** Remember one in-flight disposal for as long as it is in flight. */
  private track(disposal: Promise<void>): void {
    // The `catch` first: `ServiceProcess.dispose()` reports its own faults rather than rejecting,
    // but a rejected promise left in this set would make the pool's `dispose()` reject on behalf of
    // a child it was only waiting for. The `finally` is what takes the entry out again, whichever
    // way it settled.
    const settled = disposal.catch(() => undefined).finally(() => void this.closing.delete(settled));
    this.closing.add(settled);
  }
}
