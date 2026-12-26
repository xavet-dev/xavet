/**
 * The command table (M2Db-2, Task 5).
 *
 * Commands are the one surface where a thin client can quietly stop being one: an id in
 * `package.json` with no handler is a runtime-only failure the *user* discovers, a handler with no
 * contribution is dead code nobody can reach, and a command wired to a method the server never
 * advertised is version inference wearing a button. So the table is data -- pure, importable, with
 * no `vscode` anywhere near it -- and every one of those three is an assertion here rather than a
 * convention in `extension.ts`.
 *
 * Four properties:
 *
 * * **The manifest and the table are the same set, in both directions.** Neither may carry an entry
 *   the other does not.
 * * **Nothing reachable from a command is a mutating method.** Asserted against
 *   `src/test/support/protocol-methods.ts`, which is where that list lives now -- read-only has to
 *   mean *unreachable*, and an unreachable that is only checked against a list written in the same
 *   file would be checking itself.
 * * **The capability list is consulted before every call.** Extensibility rule 5: membership in the
 *   handshake's `methods`, never an inference from `server_version`, and never an optimistic call
 *   that finds out from the error frame.
 * * **A command invoked when there is nothing to run it against says so.** `enablement` hides a
 *   command from the palette; it does not stop `executeCommand` reaching the handler, so "there is
 *   no workspace" has to be an outcome rather than an exception.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { WorkbenchState, WorkspaceService } from "../../activation/workbench";
import {
  COMMANDS,
  COMMAND_CATEGORY,
  CommandContext,
  CommandDefinition,
  STATE_CONTEXT_KEY,
  WORKBENCH_STATE_KINDS,
  commandById,
  enablementClause,
  isEnabled,
} from "../../commands/table";
import { JsonObject } from "../../protocol/framing";
import { packageManifest } from "../support/extension-host";
import { vsCodeImports, withoutComments } from "../support/module-specifiers";
import { Notice, recorder } from "../support/notice-recorder";
import { packageRoot } from "../support/package-tree";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";

/** One workspace's service, recording what it was asked and what it was allowed to answer. */
class FakeService implements WorkspaceService {
  readonly calls: Array<{ method: string; params: JsonObject }> = [];
  started = 0;
  disposals = 0;
  advertised: readonly string[] = [...V1_READ_ONLY_METHODS];
  answer: (method: string) => Promise<JsonObject> = async (method) =>
    ({ ok: true, data: { method }, issues: [] }) as unknown as JsonObject;

  async start(): Promise<readonly string[]> {
    this.started += 1;
    return this.advertised;
  }

  supports(method: string): boolean {
    return this.advertised.includes(method);
  }

  async call(method: string, params: JsonObject = {}): Promise<JsonObject> {
    this.calls.push({ method, params });
    return this.answer(method);
  }

  async dispose(): Promise<void> {
    this.disposals += 1;
  }
}

/** A workspace, in exactly as much of `WorkspaceSession`'s shape as a command reads. */
class FakeWorkspace {
  readonly root: string;
  readonly serviceOrThrow: () => FakeService;

  constructor(root: string, serviceOrThrow: () => FakeService) {
    this.root = root;
    this.serviceOrThrow = serviceOrThrow;
  }

  service(): FakeService {
    return this.serviceOrThrow();
  }
}

/** Everything a case wants to look at after running a command. */
interface Harness {
  readonly context: CommandContext;
  readonly notices: Notice[];
  readonly refreshed: string[][];
  readonly services: Map<string, FakeService>;
}

/** A `CommandContext` over a state built from bare roots. */
function harness(options: { state?: WorkbenchState; roots?: readonly string[] } = {}): Harness {
  const services = new Map<string, FakeService>();
  const workspaces = (options.roots ?? ["/ws/alpha"]).map((root) => {
    const service = new FakeService();
    services.set(root, service);
    return new FakeWorkspace(root, () => service);
  });
  const state: WorkbenchState =
    options.state ?? ({ kind: "ready", sessions: workspaces } as unknown as WorkbenchState);
  const { notify, notices } = recorder();
  const refreshed: string[][] = [];
  return {
    context: {
      state: () => state,
      notify,
      refresh: (roots) => void refreshed.push([...roots]),
    },
    notices,
    refreshed,
    services,
  };
}

/** The command with `id`, or a failed assertion naming what the table actually holds. */
function command(id: string): CommandDefinition {
  const found = commandById(id);
  assert.ok(found !== undefined, `no command ${id} in ${COMMANDS.map((each) => each.id).join(", ")}`);
  return found;
}

/** The extension manifest, read from the package root rather than from `process.cwd()`. */
interface Manifest {
  contributes?: {
    commands?: ReadonlyArray<{
      command?: unknown;
      title?: unknown;
      category?: unknown;
      enablement?: unknown;
    }>;
    menus?: { commandPalette?: ReadonlyArray<{ command?: unknown; when?: unknown }> };
  };
}

function manifest(): Manifest {
  return packageManifest() as unknown as Manifest;
}

describe("the commands this extension contributes", () => {
  it("offers Show Workspace, Validate Workspace and Refresh, and nothing else", () => {
    assert.deepEqual(
      COMMANDS.map((each) => each.id),
      ["xavet.showWorkspace", "xavet.validateWorkspace", "xavet.refresh"],
    );
    assert.deepEqual(
      COMMANDS.map((each) => each.title),
      ["Show Workspace", "Validate Workspace", "Refresh"],
    );
    for (const each of COMMANDS) {
      assert.equal(each.category, COMMAND_CATEGORY);
    }
  });

  it("maps the two workspace commands onto the read-only methods they show", () => {
    assert.equal(command("xavet.showWorkspace").method, "workspace.show");
    assert.equal(command("xavet.validateWorkspace").method, "workspace.validate");
    // Refresh re-reads what is already open; it is not a sixth protocol method wearing a title.
    assert.equal(command("xavet.refresh").method, null);
  });

  it("enables every command only where there is a workspace to run it against", () => {
    for (const each of COMMANDS) {
      assert.deepEqual([...each.enabledIn], ["ready"], each.id);
      assert.equal(isEnabled(each, "ready"), true, each.id);
      for (const kind of WORKBENCH_STATE_KINDS.filter((k) => k !== "ready")) {
        assert.equal(isEnabled(each, kind), false, `${each.id} in ${kind}`);
      }
    }
  });

  it("writes its enablement contexts against the state key the window publishes", () => {
    // The clause is *derived* from `enabledIn` rather than written twice: a `when` string and a
    // predicate that disagreed would leave a command enabled in the palette and refusing when run.
    assert.equal(enablementClause(command("xavet.refresh")), `${STATE_CONTEXT_KEY} == ready`);
    assert.equal(STATE_CONTEXT_KEY, "xavet.state");
  });

  it("never names a mutating method", () => {
    // Read-only means unreachable, not merely unused. The list is imported rather than restated:
    // a guard checking a list written beside it would only be checking itself.
    for (const each of COMMANDS) {
      assert.ok(
        each.method === null || !M2DC_MUTATING_METHODS.includes(each.method),
        `${each.id} reaches the mutating method ${String(each.method)}`,
      );
    }
  });

  it("names only methods protocol v1.0 actually has", () => {
    // The other half of the same claim: a command pointing at a name that is in neither list is a
    // method this client invented, which the server would refuse and the user would not understand.
    for (const each of COMMANDS) {
      assert.ok(
        each.method === null || V1_READ_ONLY_METHODS.includes(each.method),
        `${each.id} names ${String(each.method)}, which is not a v1.0 method`,
      );
    }
  });

  it("stays loadable in a tier where the editor API does not exist", () => {
    const source = fs.readFileSync(path.join(packageRoot(), "src", "commands", "table.ts"), "utf8");
    assert.deepEqual(vsCodeImports(source), []);
  });
});

describe("the manifest and the table as one set", () => {
  it("contributes exactly the commands the table registers", () => {
    // Both directions, because each has its own failure: a contribution with no handler is an
    // error the user finds by running it, and a handler with no contribution is unreachable code.
    const contributed = (manifest().contributes?.commands ?? []).map((each) => each.command);

    assert.deepEqual(
      [...contributed].sort(),
      COMMANDS.map((each) => each.id).sort(),
    );
  });

  it("contributes each command's title, category and enablement from the table", () => {
    const contributed = manifest().contributes?.commands ?? [];

    for (const each of COMMANDS) {
      const entry = contributed.find((candidate) => candidate.command === each.id);
      assert.ok(entry !== undefined, each.id);
      assert.equal(entry.title, each.title);
      assert.equal(entry.category, each.category);
      assert.equal(entry.enablement, enablementClause(each));
    }
  });

  it("hides every command from the Command Palette outside its own state", () => {
    // `enablement` greys a command out; the palette `when` clause is what keeps it out of the list
    // a user reads. Both are the table's, so neither can drift from the predicate.
    const palette = manifest().contributes?.menus?.commandPalette ?? [];

    assert.deepEqual(
      palette.map((each) => each.command).sort(),
      COMMANDS.map((each) => each.id).sort(),
    );
    for (const each of COMMANDS) {
      const entry = palette.find((candidate) => candidate.command === each.id);
      assert.ok(entry !== undefined, each.id);
      assert.equal(entry.when, enablementClause(each));
    }
  });

  it("is registered by extension.ts over the table rather than by name", () => {
    // Non-vacuity for the two directions above: they compare the manifest against the table, so
    // they only say something about what *runs* if the registration is driven by the same table.
    const source = withoutComments(fs.readFileSync(path.join(packageRoot(), "src", "extension.ts"), "utf8"));

    assert.match(source, /\bCOMMANDS\b/);
    assert.match(source, /registerCommand/);
    for (const each of COMMANDS) {
      assert.ok(
        !source.includes(`"${each.id}"`),
        `extension.ts names ${each.id} literally instead of registering the table`,
      );
    }
  });
});

describe("running a command", () => {
  it("asks the service for the method the table names, for every workspace", async () => {
    const context = harness({ roots: ["/ws/alpha", "/ws/beta"] });

    const outcome = await command("xavet.showWorkspace").run(context.context);

    assert.ok(outcome.kind === "answered");
    assert.equal(outcome.method, "workspace.show");
    assert.deepEqual(
      outcome.answers.map((each) => [each.root, each.kind]),
      [
        ["/ws/alpha", "answered"],
        ["/ws/beta", "answered"],
      ],
    );
    for (const [root, service] of context.services) {
      assert.deepEqual(
        service.calls.map((call) => call.method),
        ["workspace.show"],
        root,
      );
    }
  });

  it("carries the service's answer back untouched", async () => {
    const context = harness({});
    const service = context.services.get("/ws/alpha");
    assert.ok(service !== undefined);
    service.answer = async () =>
      ({ ok: true, data: { root: "/ws/alpha", status: "draft" }, issues: [] }) as unknown as JsonObject;

    const outcome = await command("xavet.validateWorkspace").run(context.context);

    assert.ok(outcome.kind === "answered");
    assert.equal(outcome.method, "workspace.validate");
    assert.deepEqual(outcome.answers[0]?.result, {
      ok: true,
      data: { root: "/ws/alpha", status: "draft" },
      issues: [],
    });
  });

  it("negotiates the session before it asks anything", async () => {
    const context = harness({});

    await command("xavet.showWorkspace").run(context.context);

    const service = context.services.get("/ws/alpha");
    assert.ok(service !== undefined);
    assert.equal(service.started, 1, "the handshake never happened, so there was no list to check");
  });

  it("checks the advertised capability list before calling, and does not call otherwise", async () => {
    // Rule 5, at the one place a user can trigger a call directly. A server that never advertised
    // the method is not a server this client may try anyway and read the error frame from.
    const context = harness({});
    const service = context.services.get("/ws/alpha");
    assert.ok(service !== undefined);
    service.advertised = [];

    const outcome = await command("xavet.showWorkspace").run(context.context);

    assert.ok(outcome.kind === "answered");
    assert.equal(outcome.answers[0]?.kind, "unsupported");
    assert.match(String(outcome.answers[0]?.message), /workspace\.show/);
    assert.deepEqual(service.calls, [], "a method the server never advertised was called anyway");
  });

  it("reports a service that could not be reached instead of rejecting", async () => {
    // The unresolvable-executable and dead-process states are Tasks 2 and 3's typed failures; a
    // command that let one escape would surface in the editor as "command failed with an error".
    const state = {
      kind: "ready",
      sessions: [
        new FakeWorkspace("/ws/alpha", () => {
          throw new Error("No XAVET service executable could be found.");
        }),
      ],
    } as unknown as WorkbenchState;
    const failing = harness({ state });

    const outcome = await command("xavet.showWorkspace").run(failing.context);

    assert.ok(outcome.kind === "answered");
    assert.equal(outcome.answers[0]?.kind, "failed");
    assert.match(String(outcome.answers[0]?.message), /No XAVET service executable/);
    assert.ok(failing.notices.some((notice) => notice.level === "error"));
    // The harness this case actually drove, not an unrelated one that was never touched: a command
    // that could not reach the service must not have asked the views to re-read either.
    assert.deepEqual(failing.refreshed, []);
  });

  it("says what a method answered, so a successful command is not a silent one", async () => {
    // A palette entry that makes a real protocol round trip -- and spawns a service if there is
    // none -- and then reports nothing is indistinguishable from one that is broken. The answer
    // goes to the output channel as an `info`, beside the trace it belongs to.
    const alpha = new FakeService();
    alpha.answer = async () => ({ ok: true, data: { status: "draft" }, issues: [] });
    const beta = new FakeService();
    beta.answer = async () => ({
      ok: false,
      data: null,
      issues: [{ code: "workspace-not-found", message: "no workspace", location: "" }],
    });
    const state = {
      kind: "ready",
      sessions: [
        new FakeWorkspace("/ws/alpha", () => alpha),
        new FakeWorkspace("/ws/beta", () => beta),
      ],
    } as unknown as WorkbenchState;
    const context = harness({ state });

    await command("xavet.showWorkspace").run(context.context);

    const said = context.notices.filter((notice) => notice.level === "info").map((n) => n.message);
    assert.deepEqual(said, [
      "workspace.show answered for /ws/alpha: ok",
      "workspace.show answered for /ws/beta: not ok (workspace-not-found)",
    ]);
  });

  it("lets one workspace fail without taking the other down", async () => {
    const alpha = new FakeService();
    const beta = new FakeService();
    alpha.answer = async () => {
      throw new Error("the XAVET service exited unexpectedly with code 1");
    };
    const state = {
      kind: "ready",
      sessions: [
        new FakeWorkspace("/ws/alpha", () => alpha),
        new FakeWorkspace("/ws/beta", () => beta),
      ],
    } as unknown as WorkbenchState;

    const outcome = await command("xavet.showWorkspace").run(harness({ state }).context);

    assert.ok(outcome.kind === "answered");
    assert.deepEqual(
      outcome.answers.map((each) => each.kind),
      ["failed", "answered"],
    );
  });

  it("refreshes every open workspace without calling a method of its own", async () => {
    const context = harness({ roots: ["/ws/alpha", "/ws/beta"] });

    const outcome = await command("xavet.refresh").run(context.context);

    assert.ok(outcome.kind === "refreshed");
    assert.deepEqual(outcome.roots, ["/ws/alpha", "/ws/beta"]);
    assert.deepEqual(context.refreshed, [["/ws/alpha", "/ws/beta"]]);
    for (const service of context.services.values()) {
      assert.deepEqual(service.calls, []);
    }
  });
});

describe("running a command with nothing to run it against", () => {
  const states: ReadonlyArray<{ state: WorkbenchState; pattern: RegExp }> = [
    {
      state: { kind: "no-workspace", message: "no folder is open" },
      pattern: /no folder is open/,
    },
    {
      state: { kind: "trust-required", message: "waiting for you to trust this folder" },
      pattern: /trust/i,
    },
    { state: { kind: "inactive" }, pattern: /not (yet )?(started|active)/i },
  ];

  for (const { state, pattern } of states) {
    for (const each of COMMANDS) {
      it(`reports the ${state.kind} state from ${each.id} rather than throwing`, async () => {
        // `enablement` keeps a command out of the palette; it does not stop `executeCommand`
        // reaching the handler, so this is the path a keybinding or another extension takes.
        const context = harness({ state });

        const outcome = await each.run(context.context);

        assert.equal(outcome.kind, "unavailable");
        assert.ok(outcome.kind === "unavailable");
        assert.match(outcome.message, pattern);
        assert.ok(
          context.notices.some((notice) => notice.message === outcome.message),
          JSON.stringify(context.notices),
        );
        assert.deepEqual(context.refreshed, []);
      });
    }
  }

  it("enumerates every Workbench state, so no state can be unhandled", () => {
    // The list the enablement predicate is written over. A fifth state added to `workbench.ts`
    // without a decision here would otherwise silently be treated as "not ready" -- and while
    // `WORKBENCH_STATE_KINDS` was typed `readonly WorkbenchStateKind[]`, which any *subset*
    // satisfies, neither the typecheck nor this comparison against a hand-written copy caught it.
    // It is built from a `Record<WorkbenchStateKind, true>` now, so the typecheck catches it first.
    assert.deepEqual([...WORKBENCH_STATE_KINDS].sort(), [
      "inactive",
      "no-workspace",
      "ready",
      "trust-required",
    ]);

    // Non-vacuity: every kind here is a state some `WorkbenchState` value really has, and every
    // command's `enabledIn` names only kinds from this list.
    for (const each of COMMANDS) {
      for (const kind of each.enabledIn) {
        assert.ok(WORKBENCH_STATE_KINDS.includes(kind), `${each.id} is enabled in ${kind}`);
      }
    }
  });
});
