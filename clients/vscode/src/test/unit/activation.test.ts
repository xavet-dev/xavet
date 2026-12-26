/**
 * Activation, workspace detection and the trust gate (M2Db-2, Task 4).
 *
 * This is where the extension stops being a library and starts being something the editor runs, and
 * it is the one task in this plan where getting it wrong costs more than a broken view. Four
 * properties, and none of them needs a running editor:
 *
 * * **An untrusted workspace activates, and does nothing else.** The manifest declares
 *   `untrustedWorkspaces.supported: "limited"` rather than `false` precisely so that the extension
 *   *has a voice* in an untrusted window -- a disabled extension cannot say why it is absent, and no
 *   in-process test could observe it either. So the claim is a positive one: it activates, registers
 *   no view, spawns no process, and reports an explicit "trust required" state.
 * * **A folder is an assessment workspace because `workspace.show` says so.** Not because it holds
 *   a file called `workspace.yaml` -- that name is common enough that its presence proves nothing --
 *   and `workspace.open_workspace` already names the distinction with stable codes.
 * * **The `root` on the wire is absolute and already resolved.** Protocol §3.2 resolves nothing on
 *   the client's behalf: a relative root is *answered*, against the server process's working
 *   directory, so the client can neither predict nor verify which workspace it described. That makes
 *   absoluteness this side's obligation. `fsPath` is already absolute, so an `isAbsolute` check
 *   alone would assert nothing -- the case that matters is a **symlinked** root, which is why the
 *   resolution goes through `realpath` and happens exactly once per folder.
 * * **Nothing is spawned until something needs it, and everything is disposed with the window.** A
 *   service process started for a workspace nobody looked at is a process nobody remembers to stop.
 *
 * Every port here is the shape `extension.ts` builds from the real API, so the fakes below are not
 * mimicry: `TrustFlag` mirrors `workspace.isTrusted` / `onDidGrantWorkspaceTrust`, `FolderList`
 * mirrors `workspace.workspaceFolders`, and `RealPath` mirrors `fs.realpathSync.native`.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import {
  FolderList,
  NOT_A_WORKSPACE_CODES,
  RealPath,
  ServiceResultJson,
  WORKSPACE_SHOW_METHOD,
  classifyWorkspaceShow,
  isServiceResult,
  resolveWorkspaceRoots,
} from "../../activation/detect";
import {
  TRUST_REQUIRED_MESSAGE,
  TrustFlag,
  decideTrust,
  whenTrustGranted,
} from "../../activation/trust";
import {
  Workbench,
  WorkbenchPorts,
  WorkbenchState,
  WorkspaceService,
  unavailableServices,
} from "../../activation/workbench";
import { JsonObject } from "../../protocol/framing";
import { askMethod } from "../../views/model";
import { vsCodeImports } from "../support/module-specifiers";
import { Notice, recorder } from "../support/notice-recorder";
import { packageRoot, repositoryRoot, typeScriptSourcesUnder } from "../support/package-tree";
import { issue, result } from "../support/view-fixtures";

/** A `FolderList` from bare paths, in the `{uri: {fsPath}}` shape VS Code hands over. */
function folders(...paths: readonly string[]): FolderList {
  return paths.map((fsPath) => ({ uri: { fsPath } }));
}

/** A `RealPath` over a literal table; an unlisted path resolves to itself. */
function links(table: Readonly<Record<string, string>>): RealPath {
  return (given) => table[given] ?? given;
}

/** A `RealPath` that counts what it was asked, so "resolved once" is observable. */
function countingRealPath(table: Readonly<Record<string, string>> = {}): RealPath & { asked: string[] } {
  const asked: string[] = [];
  const resolve = (given: string): string => {
    asked.push(given);
    return table[given] ?? given;
  };
  return Object.assign(resolve, { asked });
}

/** A `TrustFlag` whose grant can be fired by the test. */
function trustFlag(isTrusted: boolean) {
  const listeners: Array<() => void> = [];
  let disposals = 0;
  return {
    flag: {
      get isTrusted(): boolean {
        return isTrusted;
      },
      onDidGrantTrust(listener: () => void) {
        listeners.push(listener);
        return {
          dispose(): void {
            disposals += 1;
          },
        };
      },
    } satisfies TrustFlag,
    grant(): void {
      isTrusted = true;
      for (const listener of [...listeners]) {
        listener();
      }
    },
    get subscriptions(): number {
      return listeners.length;
    },
    get disposals(): number {
      return disposals;
    },
  };
}

/**
 * A stand-in for one workspace's service process, counting the disposals this suite asserts on.
 *
 * Deliberately thinner than the view suites' `FakeService` (`src/test/support/view-fixtures.ts`):
 * what activation is about is *whether* a service is asked for and *whether* it is disposed, not
 * what it answers, so this one records neither calls nor handshakes -- fields nothing read.
 */
class FakeService implements WorkspaceService {
  disposals = 0;
  answers: (method: string) => Promise<JsonObject> = async () =>
    result(true, {}) as unknown as JsonObject;
  advertised: readonly string[] = [WORKSPACE_SHOW_METHOD];

  async start(): Promise<readonly string[]> {
    return this.advertised;
  }

  supports(method: string): boolean {
    return this.advertised.includes(method);
  }

  async call(method: string): Promise<JsonObject> {
    return this.answers(method);
  }

  async dispose(): Promise<void> {
    this.disposals += 1;
  }
}

/** A `ServiceProvider` that hands out `FakeService`s and remembers which roots asked. */
class FakeServices {
  readonly requested: string[] = [];
  readonly made = new Map<string, FakeService>();
  disposals = 0;

  forWorkspace(root: string): FakeService {
    this.requested.push(root);
    const existing = this.made.get(root);
    if (existing !== undefined) {
      return existing;
    }
    const created = new FakeService();
    this.made.set(root, created);
    return created;
  }

  async closeWorkspace(root: string): Promise<void> {
    await this.made.get(root)?.dispose();
  }

  async dispose(): Promise<void> {
    this.disposals += 1;
    for (const service of this.made.values()) {
      await service.dispose();
    }
  }
}

/** Everything a `Workbench` case wants to look at afterwards. */
interface Harness {
  readonly workbench: Workbench;
  readonly services: FakeServices;
  /** How many times the Workbench asked its factory for a provider at all. */
  readonly providerBuilds: () => number;
  readonly notices: Notice[];
  readonly registrations: number;
  readonly viewDisposals: number;
  readonly trust: ReturnType<typeof trustFlag>;
  /** Every state the Workbench announced, in order -- what `extension.ts` publishes as a key. */
  readonly announced: WorkbenchState[];
}

/** Build a `Workbench` over fakes; every option replaces the port it names, and none is required. */
function harness(options: {
  trusted?: boolean;
  paths?: readonly string[];
  realpath?: RealPath;
  services?: FakeServices;
}): Harness {
  const trust = trustFlag(options.trusted ?? true);
  const services = options.services ?? new FakeServices();
  const { notify, notices } = recorder();
  const announced: WorkbenchState[] = [];
  const counters = { registrations: 0, viewDisposals: 0, providerBuilds: 0 };
  const ports: WorkbenchPorts = {
    trust: trust.flag,
    folders: folders(...(options.paths ?? ["/ws/alpha"])),
    realpath: options.realpath ?? links({}),
    // A factory, counted: building one is what resolves the executable in the real extension, and
    // "a window that shows nothing resolves nothing" is a claim only the count can make.
    services: () => {
      counters.providerBuilds += 1;
      return services;
    },
    registerViews: () => {
      counters.registrations += 1;
      return {
        dispose(): void {
          counters.viewDisposals += 1;
        },
      };
    },
    notify,
    announce: (state) => void announced.push(state),
  };
  const workbench = new Workbench(ports);
  return {
    workbench,
    services,
    providerBuilds: () => counters.providerBuilds,
    notices,
    trust,
    announced,
    get registrations(): number {
      return counters.registrations;
    },
    get viewDisposals(): number {
      return counters.viewDisposals;
    },
  };
}

describe("the trust decision", () => {
  it("reports an untrusted window as a state with something to say", () => {
    const decision = decideTrust(trustFlag(false).flag);

    assert.equal(decision.kind, "trust-required");
    assert.ok(decision.kind === "trust-required");
    assert.equal(decision.message, TRUST_REQUIRED_MESSAGE);
    // "Says so plainly" is the whole reason the manifest declares `"limited"` rather than `false`:
    // a message that does not name trust cannot be acted on.
    assert.match(decision.message, /trust/i);
  });

  it("lets a trusted window proceed", () => {
    assert.deepEqual(decideTrust(trustFlag(true).flag), { kind: "trusted" });
  });

  it("waits for a grant only while there is something to wait for", () => {
    const untrusted = trustFlag(false);
    whenTrustGranted(untrusted.flag, () => undefined);
    assert.equal(untrusted.subscriptions, 1);

    const trusted = trustFlag(true);
    whenTrustGranted(trusted.flag, () => undefined);
    assert.equal(trusted.subscriptions, 0, "a trusted window has no grant to wait for");
  });

  it("reacts to a grant exactly once, and stops listening afterwards", () => {
    const untrusted = trustFlag(false);
    let fired = 0;
    whenTrustGranted(untrusted.flag, () => void (fired += 1));

    untrusted.grant();
    untrusted.grant();

    assert.equal(fired, 1);
  });

  it("stops waiting when its subscription is disposed", () => {
    const untrusted = trustFlag(false);
    let fired = 0;
    whenTrustGranted(untrusted.flag, () => void (fired += 1)).dispose();

    untrusted.grant();

    assert.equal(fired, 0);
    assert.equal(untrusted.disposals, 1);
  });
});

describe("resolving a workspace root before it goes on the wire", () => {
  it("follows a symlinked folder to the path the service will see", () => {
    // The case protocol §3.2 is actually about. `workspaceFolders[].uri.fsPath` is already
    // absolute, so an `isAbsolute` check alone would pass and change nothing; on macOS the system
    // temporary directory is itself a symlink, which is how the CLI (`Path.resolve`) and the
    // protocol (resolves nothing) end up disagreeing about a link rather than about the contract.
    const [folder] = resolveWorkspaceRoots(folders("/tmp/ws"), links({ "/tmp/ws": "/private/tmp/ws" }));

    assert.ok(folder !== undefined);
    assert.equal(folder.root, "/private/tmp/ws");
    assert.equal(folder.folderPath, "/tmp/ws");
    assert.equal(folder.usable, true);
    assert.equal(folder.problem, null);
  });

  it("resolves a real symlink on this machine to its target", () => {
    // The fake above proves the wiring; this proves the wiring is aimed at something real.
    const base = fs.mkdtempSync(path.join(os.tmpdir(), "xavet-activation-"));
    try {
      const target = path.join(base, "target");
      const link = path.join(base, "link");
      fs.mkdirSync(target);
      fs.symlinkSync(target, link, "dir");

      const [folder] = resolveWorkspaceRoots(folders(link), fs.realpathSync.native);

      assert.ok(folder !== undefined);
      assert.equal(folder.root, fs.realpathSync.native(target));
      assert.notEqual(folder.root, link);
    } finally {
      fs.rmSync(base, { recursive: true, force: true });
    }
  });

  it("keeps an unlinked folder exactly as the editor gave it", () => {
    const [folder] = resolveWorkspaceRoots(folders("/ws/alpha"), links({}));

    assert.ok(folder !== undefined);
    assert.equal(folder.root, "/ws/alpha");
    assert.equal(folder.problem, null);
  });

  it("asks the resolver once per folder", () => {
    const realpath = countingRealPath();

    resolveWorkspaceRoots(folders("/ws/alpha", "/ws/beta"), realpath);

    assert.deepEqual(realpath.asked, ["/ws/alpha", "/ws/beta"]);
  });

  it("answers nothing for a window with no folder open", () => {
    assert.deepEqual(resolveWorkspaceRoots(undefined, links({})), []);
    assert.deepEqual(resolveWorkspaceRoots([], links({})), []);
  });

  it("falls back to the folder's own path when the resolver refuses", () => {
    // `realpathSync` throws for a path that does not exist. The folder is still absolute and still
    // describable, so the honest answer is to say what happened rather than to drop the workspace.
    const [folder] = resolveWorkspaceRoots(folders("/ws/gone"), () => {
      throw new Error("ENOENT: no such file or directory");
    });

    assert.ok(folder !== undefined);
    assert.equal(folder.root, "/ws/gone");
    assert.equal(folder.usable, true);
    assert.ok(folder.problem !== null);
    assert.match(folder.problem, /ENOENT/);
  });

  it("refuses to call a folder usable when its root is not absolute", () => {
    // §3.2 makes absoluteness the client's obligation and pins the server's non-enforcement with a
    // test of its own: a relative root is *answered*, against the server's working directory. A
    // workspace this client cannot describe unambiguously is one it must not describe at all.
    const [folder] = resolveWorkspaceRoots(folders("/ws/alpha"), () => "relative/path");

    assert.ok(folder !== undefined);
    assert.equal(folder.usable, false);
    assert.ok(folder.problem !== null);
    assert.match(folder.problem, /absolute/i);
  });
});

describe("deciding whether a folder is an assessment workspace", () => {
  // `classifyWorkspaceShow` is the *whole* of this rule and the only copy of it: `workspaceView.ts`
  // calls it with the `workspace.show` reading it already made, which is how the rule runs in the
  // extension that ships rather than only here. What it is handed is an *answer*, never a file --
  // "is there a `workspace.yaml`?" is the question this client deliberately does not ask, and
  // `workspaceView.test.ts` pins that no view state is derived from anything but a reading.

  it("confirms a workspace the service opened", () => {
    const detection = classifyWorkspaceShow(
      "/ws/alpha",
      result(true, { root: "/ws/alpha", workspace_version: 1, status: "draft" }),
    );

    assert.equal(detection.kind, "assessment-workspace");
    assert.ok(detection.kind === "assessment-workspace");
    assert.deepEqual(detection.data, { root: "/ws/alpha", workspace_version: 1, status: "draft" });
    assert.deepEqual(detection.issues, []);
  });

  for (const code of NOT_A_WORKSPACE_CODES) {
    it(`reports ${code} as "not an assessment workspace"`, () => {
      const detection = classifyWorkspaceShow("/ws/alpha", result(false, null, [issue(code)]));

      assert.equal(detection.kind, "not-an-assessment-workspace");
      assert.ok(detection.kind === "not-an-assessment-workspace");
      assert.equal(detection.recognized, true);
      assert.deepEqual(
        detection.issues.map((each) => each.code),
        [code],
      );
      assert.match(detection.message, /assessment workspace/i);
    });
  }

  it("names exactly the codes `open_workspace` says it produces", () => {
    // Read out of `workspace.py` rather than copied into this file: a list compared against a
    // second copy of itself proves only that somebody typed it twice. `open_workspace`'s docstring
    // enumerates the five it converts, and a sixth appearing there without appearing in
    // `NOT_A_WORKSPACE_CODES` is a folder this client would silently mislabel.
    const source = fs.readFileSync(
      path.join(repositoryRoot(), "tools", "assessment", "workbench", "workspace.py"),
      "utf8",
    );
    const docstring = /def open_workspace\([\s\S]*?"""([\s\S]*?)"""/.exec(source)?.[1] ?? "";
    assert.ok(docstring.length > 0, "open_workspace's docstring could not be read");
    const named = [...docstring.matchAll(/`(workspace-[a-z-]+|un[a-z-]+)`/g)].map(
      (match) => match[1] as string,
    );
    assert.deepEqual([...new Set(named)].sort(), [...NOT_A_WORKSPACE_CODES].sort());
  });

  it("still says so for a refusal it does not recognise, without claiming to", () => {
    // A code this client has never heard of is still a workspace it could not open. What it must
    // not do is pretend the code was one of the five it knows how to explain.
    const detection = classifyWorkspaceShow(
      "/ws/alpha",
      result(false, null, [issue("workspace-lock-held")]),
    );

    assert.equal(detection.kind, "not-an-assessment-workspace");
    assert.ok(detection.kind === "not-an-assessment-workspace");
    assert.equal(detection.recognized, false);
    assert.deepEqual(
      detection.issues.map((each) => each.code),
      ["workspace-lock-held"],
    );
  });

  it("never drops the issues it was given", () => {
    const detection = classifyWorkspaceShow(
      "/ws/alpha",
      result(false, null, [issue("workspace-not-found"), issue("workspace-manifest-invalid")]),
    );

    assert.ok(detection.kind === "not-an-assessment-workspace");
    assert.equal(detection.issues.length, 2);
  });

  it("ends its sentence whether or not there was a code to name", () => {
    const detailed = classifyWorkspaceShow("/ws/a", result(false, null, [issue("workspace-not-found")]));
    const bare = classifyWorkspaceShow("/ws/a", result(false, null, []));

    assert.ok(detailed.kind === "not-an-assessment-workspace" && detailed.message.endsWith("."));
    assert.ok(bare.kind === "not-an-assessment-workspace" && bare.message.endsWith("."));
  });
});

describe("the structural check a reply has to pass", () => {
  // Each case fails exactly one condition, so dropping any one of them from `isServiceResult`
  // turns a case red. A single all-conditions-fail witness would let three of the four be deleted.
  const cases: ReadonlyArray<readonly [string, unknown]> = [
    ["nothing at all", null],
    ["an array", [] as unknown],
    ["no `ok`", { data: null, issues: [] }],
    ["an `ok` that is not a boolean", { ok: "yes", data: null, issues: [] }],
    ["no `data` key", { ok: true, issues: [] }],
    ["`issues` that is not an array", { ok: true, data: null, issues: {} }],
    ["an issue entry that is not an object", { ok: true, data: null, issues: [null] }],
    ["an issue entry with no `code`", { ok: true, data: null, issues: [{ message: "m", location: "" }] }],
    ["an issue entry with no `message`", { ok: true, data: null, issues: [{ code: "c", location: "" }] }],
    ["an issue entry with no `location`", { ok: true, data: null, issues: [{ code: "c", message: "m" }] }],
  ];

  for (const [what, value] of cases) {
    it(`rejects ${what}`, () => {
      assert.equal(isServiceResult(value), false);
    });
  }

  it("accepts what the protocol actually delivers", () => {
    assert.equal(isServiceResult(result(true, { root: "/ws" }, [issue("some-code")])), true);
  });

  it("keeps a malformed issue entry out of the tree rather than throwing on it", () => {
    // `issues: [null]` used to pass `Array.isArray` and then throw a `TypeError` two layers up, at
    // the first `each.code`, taking a whole view down with it.
    const reply = { ok: false, data: null, issues: [null] } as unknown as ServiceResultJson;

    assert.equal(isServiceResult(reply), false);
    assert.doesNotThrow(() => classifyWorkspaceShow("/ws/a", result(false, null, [])));
  });
});

describe("activating in an untrusted workspace", () => {
  // The last two cases run in a *trusted* window on purpose, and stay here rather than moving to
  // the trusted describe below: each is the non-vacuity control for a claim above it. "no view was
  // registered" and "these are the states that were announced" are both satisfied by a registrar
  // or an announcer nobody ever calls, so the controls belong beside what they defend.
  it("activates, and reports that trust is what is missing", () => {
    const context = harness({ trusted: false });

    const state = context.workbench.start();

    assert.equal(state.kind, "trust-required");
    assert.ok(state.kind === "trust-required");
    assert.equal(state.message, TRUST_REQUIRED_MESSAGE);
    assert.ok(
      context.notices.some((notice) => notice.message === TRUST_REQUIRED_MESSAGE),
      JSON.stringify(context.notices),
    );
  });

  it("registers no view", () => {
    const context = harness({ trusted: false });

    context.workbench.start();

    assert.equal(context.registrations, 0);
  });

  it("resolves no executable, so it cannot raise the error a machine without one earns", () => {
    // `onStartupFinished` activates this extension in every window. Building the service provider
    // is what *resolves* the executable, and an unresolvable one is reported as an error
    // notification -- so a provider built here would put a modal error in front of every untrusted
    // window on a machine with no distribution installed, in the one window where the manifest
    // promises the Workbench registers nothing and starts nothing.
    const context = harness({ trusted: false });

    context.workbench.start();

    assert.equal(context.providerBuilds(), 0, "an untrusted window resolved an executable");
  });

  it("resolves once the grant makes it a window that could use a service", () => {
    const context = harness({ trusted: false });
    context.workbench.start();
    assert.equal(context.providerBuilds(), 0);

    context.trust.grant();

    assert.equal(context.workbench.state.kind, "ready");
    assert.equal(context.providerBuilds(), 1, "the grant did not make the window resolve");

    // And exactly once for the window: `start()` is safe to run twice, and a second provider would
    // be a second process pool that nothing would ever close.
    context.workbench.start();
    assert.equal(context.providerBuilds(), 1, "a re-start built a second service provider");
  });

  it("has no provider to dispose, so its teardown resolves nothing either", async () => {
    const context = harness({ trusted: false });
    context.workbench.start();

    await context.workbench.dispose();

    assert.equal(context.providerBuilds(), 0, "the teardown resolved an executable");
    assert.equal(context.services.disposals, 0);
  });

  it("spawns no process", () => {
    const context = harness({ trusted: false });

    context.workbench.start();

    assert.deepEqual(context.services.requested, []);
    assert.deepEqual(context.workbench.sessions, []);
  });

  it("brings the views up when trust is granted, without a reload", () => {
    // The `onDidGrantWorkspaceTrust` half of the `TrustFlag` port exists for exactly this: an
    // extension that needed a window reload after a grant would make the trust prompt feel broken.
    const context = harness({ trusted: false });
    context.workbench.start();
    assert.equal(context.registrations, 0);

    context.trust.grant();

    assert.equal(context.workbench.state.kind, "ready");
    assert.equal(context.registrations, 1);
  });

  it("announces the state a trust grant arrived at, not the one before it", () => {
    // The grant re-runs `start()` and nobody is holding that call, so the state has to leave through
    // a port. A window whose folders do not resolve becomes `no-workspace` after the grant, and
    // without this the `xavet.state` key would still say `trust-required` -- every contributed
    // command greyed out, and `NO_WORKSPACE_MESSAGE` never shown.
    const context = harness({ trusted: false, realpath: () => "relative/path" });
    context.workbench.start();
    assert.deepEqual(
      context.announced.map((state) => state.kind),
      ["trust-required"],
    );

    context.trust.grant();

    assert.deepEqual(
      context.announced.map((state) => state.kind),
      ["trust-required", "no-workspace"],
    );
  });

  it("announces every state it settles on, including the first", () => {
    const context = harness({});

    context.workbench.start();

    assert.deepEqual(
      context.announced.map((state) => state.kind),
      ["ready"],
    );
  });

  it("registers exactly one view registration when a trusted window starts", () => {
    // Non-vacuity for the three assertions above: the registrar is reached on the trusted path, so
    // "no view registered" is evidence about the trust gate rather than about a port nobody calls.
    const context = harness({ trusted: true });

    context.workbench.start();

    assert.equal(context.registrations, 1);
  });
});

describe("activating in a trusted window", () => {
  it("reports a window with no folder open as its own state", () => {
    const context = harness({ paths: [] });

    const state = context.workbench.start();

    assert.equal(state.kind, "no-workspace");
    assert.ok(state.kind === "no-workspace");
    assert.match(state.message, /folder/i);
    assert.equal(context.registrations, 0);
    assert.deepEqual(context.services.requested, []);
    // Same rule as the untrusted window above, for the other window that shows nothing: a window
    // with no folder cannot use a service, so it does not resolve one and cannot report that the
    // machine has none.
    assert.equal(context.providerBuilds(), 0, "a window with no folder resolved an executable");
  });

  it("does not spawn a service until a view actually needs one", () => {
    const context = harness({});

    context.workbench.start();
    assert.deepEqual(context.services.requested, [], "activation spawned a service by itself");

    const [session] = context.workbench.sessions;
    assert.ok(session !== undefined);
    assert.equal(session.spawned, false);

    session.service();

    assert.deepEqual(context.services.requested, ["/ws/alpha"]);
    assert.equal(session.spawned, true);
  });

  it("keeps one service per workspace however often it is asked", () => {
    // The invariant belongs to the provider, and the session leans on it rather than duplicating
    // it: asking twice is two questions and one answer, which is what makes a replaced process
    // (a failed handshake disposes its own) reach the session at all.
    const context = harness({});
    context.workbench.start();
    const [session] = context.workbench.sessions;
    assert.ok(session !== undefined);

    const first = session.service();
    const second = session.service();

    assert.equal(first, second);
    assert.equal(context.services.made.size, 1);
  });

  it("hands every call the resolved root, resolved once at activation", async () => {
    // Not re-resolved per call, and never taken raw from `workspaceFolders`: the folder is followed
    // through its symlink exactly once, and that one value is the workspace's identity afterwards.
    const realpath = countingRealPath({ "/tmp/ws": "/private/tmp/ws" });
    const context = harness({ paths: ["/tmp/ws"], realpath });

    context.workbench.start();
    const [session] = context.workbench.sessions;
    assert.ok(session !== undefined);
    assert.equal(session.root, "/private/tmp/ws");

    await session.service().call(WORKSPACE_SHOW_METHOD);
    await session.service().call(WORKSPACE_SHOW_METHOD);

    assert.deepEqual(realpath.asked, ["/tmp/ws"], "the root was resolved more than once");
    assert.deepEqual(context.services.requested, ["/private/tmp/ws", "/private/tmp/ws"]);
  });

  it("asks the provider for this workspace's service rather than caching one of its own", () => {
    // The provider owns the one-process-per-root invariant, and a session that memoized a reference
    // would keep handing back a process that disposed itself after a failed handshake -- which is
    // what made one failure permanent for the window's lifetime.
    const context = harness({});
    context.workbench.start();
    const [session] = context.workbench.sessions;
    assert.ok(session !== undefined);

    const replacement = new FakeService();
    session.service();
    context.services.made.set("/ws/alpha", replacement);

    assert.equal(session.service(), replacement);
  });

  it("checks the advertised capability list before calling", () => {
    // Extensibility rules 4 and 5: membership in the handshake's `methods`, never an inference from
    // `server_version`. `client.ts` enforces it on the way out; this is the view side agreeing.
    const context = harness({});
    context.workbench.start();
    const [session] = context.workbench.sessions;
    assert.ok(session !== undefined);
    const service = context.services.forWorkspace("/ws/alpha");
    service.advertised = [];

    assert.equal(session.service().supports(WORKSPACE_SHOW_METHOD), false);
    service.advertised = [WORKSPACE_SHOW_METHOD];
    assert.equal(session.service().supports(WORKSPACE_SHOW_METHOD), true);
  });

  it("reports a folder it cannot describe unambiguously rather than describing it", () => {
    const context = harness({ realpath: () => "relative/path" });

    const state = context.workbench.start();

    assert.equal(state.kind, "no-workspace");
    assert.ok(
      context.notices.some((notice) => /absolute/i.test(notice.message)),
      JSON.stringify(context.notices),
    );
  });
});

describe("a multi-root window", () => {
  it("gives every folder its own workspace, with its own resolved root", () => {
    const context = harness({
      paths: ["/tmp/alpha", "/ws/beta"],
      realpath: links({ "/tmp/alpha": "/private/tmp/alpha" }),
    });

    context.workbench.start();

    assert.deepEqual(
      context.workbench.sessions.map((session) => session.root),
      ["/private/tmp/alpha", "/ws/beta"],
    );
  });

  it("gives every folder its own service process", () => {
    const context = harness({ paths: ["/ws/alpha", "/ws/beta"] });
    context.workbench.start();

    const [alpha, beta] = context.workbench.sessions;
    assert.ok(alpha !== undefined && beta !== undefined);

    assert.notEqual(alpha.service(), beta.service());
    assert.deepEqual(context.services.requested, ["/ws/alpha", "/ws/beta"]);
  });

  it("lets one folder fail detection without disturbing the other", async () => {
    const services = new FakeServices();
    const context = harness({ paths: ["/ws/alpha", "/ws/beta"], services });
    context.workbench.start();
    const [alpha, beta] = context.workbench.sessions;
    assert.ok(alpha !== undefined && beta !== undefined);

    services.forWorkspace("/ws/alpha").answers = async () =>
      result(false, null, [issue("workspace-not-found")]) as unknown as JsonObject;
    services.forWorkspace("/ws/beta").answers = async () =>
      result(true, { root: "/ws/beta", status: "draft" }) as unknown as JsonObject;

    const classify = async (session: (typeof context.workbench.sessions)[number]) =>
      classifyWorkspaceShow(
        session.root,
        (await session.service().call(WORKSPACE_SHOW_METHOD)) as unknown as ServiceResultJson,
      ).kind;

    assert.equal(await classify(alpha), "not-an-assessment-workspace");
    assert.equal(await classify(beta), "assessment-workspace");
  });

  it("shows a folder that resolves onto another one only once", () => {
    // Two folders resolving to one directory -- the same folder added twice, or two symlinks to it
    // -- would otherwise become two sessions for one root: two service processes holding the same
    // lock-bearing tree, and two tree nodes with the same id, which the editor rejects outright.
    const context = harness({
      paths: ["/ws/alpha", "/link/alpha"],
      realpath: links({ "/link/alpha": "/ws/alpha" }),
    });

    const state = context.workbench.start();

    assert.ok(state.kind === "ready");
    assert.deepEqual(
      state.sessions.map((session) => session.root),
      ["/ws/alpha"],
    );
    assert.ok(
      context.notices.some((notice) => /already holds/.test(notice.message)),
      JSON.stringify(context.notices),
    );
  });

  it("registers its views once for the window, over every workspace", () => {
    const context = harness({ paths: ["/ws/alpha", "/ws/beta"] });

    const state = context.workbench.start();

    assert.ok(state.kind === "ready");
    assert.equal(state.sessions.length, 2);
    assert.equal(context.registrations, 1);
  });
});

describe("deactivation", () => {
  it("disposes every service process it started", async () => {
    const context = harness({ paths: ["/ws/alpha", "/ws/beta"] });
    context.workbench.start();
    for (const session of context.workbench.sessions) {
      session.service();
    }

    await context.workbench.dispose();

    assert.equal(context.services.disposals, 1);
    assert.equal(context.services.made.size, 2);
    for (const service of context.services.made.values()) {
      // Exactly once, not "at least once": `>=` is satisfied by the fake disposing its own map and
      // would hold whether or not `Workbench` ever reached the provider.
      assert.equal(service.disposals, 1, "a service process outlived the window");
    }
  });

  it("disposes the view registration", async () => {
    const context = harness({});
    context.workbench.start();

    await context.workbench.dispose();

    assert.equal(context.viewDisposals, 1);
  });

  it("stops waiting for a trust grant it will never use", async () => {
    const context = harness({ trusted: false });
    context.workbench.start();

    await context.workbench.dispose();

    assert.equal(context.trust.disposals, 1);
  });

  it("disposes once, however often it is called", async () => {
    const context = harness({});
    context.workbench.start();

    await context.workbench.dispose();
    await context.workbench.dispose();

    assert.equal(context.services.disposals, 1);
    assert.equal(context.viewDisposals, 1);
  });

  it("refuses to start again after disposal", () => {
    const context = harness({});
    context.workbench.start();
    void context.workbench.dispose();

    assert.throws(() => context.workbench.start(), /disposed/i);
  });
});

describe("a workbench with no service to talk to", () => {
  it("turns an unresolvable executable into a state every workspace reports", async () => {
    // State 4 of the plan's table is Task 2's message; what activation owes is that the message
    // survives all the way to a view instead of becoming a rejected promise nobody catches. So the
    // Workbench is wired *with* the unavailable provider -- the earlier version of this case built
    // one and then ran an ordinary `FakeServices` harness beside it, which asserted only that a
    // helper throws when called directly and never observed the integration at all.
    const message = "No XAVET service executable could be found.";
    const workbench = new Workbench({
      trust: trustFlag(true).flag,
      folders: folders("/ws/alpha"),
      realpath: links({}),
      services: () => unavailableServices(message),
      registerViews: () => ({ dispose(): void {} }),
      notify: () => undefined,
      announce: () => undefined,
    });

    const state = workbench.start();

    assert.ok(state.kind === "ready", "a window with no service still holds its workspaces");
    const [session] = state.sessions;
    assert.ok(session !== undefined);

    // What a view sees: `askMethod` catches this and renders `service-unavailable` (rows 4 and 6).
    const outcome = await askMethod(session, WORKSPACE_SHOW_METHOD);
    assert.ok(outcome.kind === "failed");
    assert.equal(outcome.message, message);

    // And disposal of a provider that never made anything is still a no-op that answers.
    await workbench.dispose();
  });
});

describe("the untrusted-workspace capability the manifest declares", () => {
  interface Manifest {
    capabilities?: {
      untrustedWorkspaces?: { supported?: unknown; description?: unknown };
    };
  }

  function capability(): { supported?: unknown; description?: unknown } {
    const manifest: Manifest = JSON.parse(
      fs.readFileSync(path.join(packageRoot(), "package.json"), "utf8"),
    );
    const declared = manifest.capabilities?.untrustedWorkspaces;
    assert.ok(declared !== undefined, "capabilities.untrustedWorkspaces is not declared");
    return declared;
  }

  it('declares "limited" rather than false', () => {
    // `false` disables the extension outright: it never activates, so it has no voice in the window
    // and no in-process test can observe it. `"limited"` activates and is expected to restrict
    // itself, which is the behaviour this task actually implements and tests.
    assert.equal(capability().supported, "limited");
  });

  it("carries the description VS Code shows in the trust UI", () => {
    const { description } = capability();
    assert.equal(typeof description, "string");
    assert.ok(typeof description === "string" && description.length > 0);
    assert.match(description, /trust/i);
  });
});

describe("which modules may name the editor API", () => {
  it("finds vscode imported by extension.ts and by nothing else that ships", () => {
    // The rule is not stylistic. `npm test` is plain Mocha under plain Node, where `vscode` is not
    // an npm package at all -- `@types/vscode` ships types with no runtime -- so a compiled
    // `require("vscode")` anywhere the unit tier loads throws `MODULE_NOT_FOUND`. Every module this
    // plan adds is therefore a pure function over an injected port, and this is the guard that says
    // so about the code that *ships*.
    const src = path.join(packageRoot(), "src");
    const testTree = path.join(src, "test") + path.sep;

    const importers = typeScriptSourcesUnder(src)
      .filter((file) => !file.startsWith(testTree))
      .filter((file) => vsCodeImports(fs.readFileSync(file, "utf8")).length > 0)
      .map((file) => path.relative(packageRoot(), file).split(path.sep).join("/"));

    assert.deepEqual(importers, ["src/extension.ts"]);
  });

  it("excludes the Extension Host tier deliberately, not accidentally", () => {
    // `src/test/integration/**` runs *inside* the host and legitimately imports `vscode`; written
    // over all of `src/**` the guard above would be red on arrival and the cure would be to delete
    // the integration tier. This asserts the exclusion is load-bearing rather than decorative.
    const integration = path.join(packageRoot(), "src", "test", "integration");
    const hostImporters = typeScriptSourcesUnder(integration).filter(
      (file) => vsCodeImports(fs.readFileSync(file, "utf8")).length > 0,
    );

    assert.ok(hostImporters.length > 0, "no Extension Host module imports vscode; is the tier gone?");
  });

  it("walks a tree that actually holds the modules it guards", () => {
    // Non-vacuity: a clean scan means clean code only if the walk found something to scan.
    const shipped = typeScriptSourcesUnder(path.join(packageRoot(), "src")).filter(
      (file) => !file.includes(`${path.sep}test${path.sep}`),
    );

    assert.ok(shipped.length >= 5, `expected the shipped modules, found ${shipped.length}`);
    assert.ok(shipped.some((file) => file.endsWith(`${path.sep}extension.ts`)));
    assert.ok(shipped.some((file) => file.endsWith(`${path.sep}detect.ts`)));
  });

  it("keeps the activation modules pure", () => {
    for (const name of ["trust.ts", "detect.ts", "workbench.ts"]) {
      const source = fs.readFileSync(path.join(packageRoot(), "src", "activation", name), "utf8");
      assert.deepEqual(vsCodeImports(source), [], `${name} imports vscode`);
    }
  });
});
