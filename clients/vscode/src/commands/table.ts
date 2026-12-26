/**
 * The command table (M2Db-2, Task 5).
 *
 * A command is the one surface where the user *drives* this extension rather than reading it, and
 * it is where a thin client most easily stops being one. Three failure modes are structural rather
 * than accidental, and all three are answered by making the table **data** instead of a sequence of
 * `registerCommand` calls in `extension.ts`:
 *
 * * **A contribution with no handler.** `package.json` promises the id; nothing implements it; the
 *   user finds out by running it. Here the manifest and {@link COMMANDS} are asserted to be the
 *   same set in both directions, which is only a real claim because `extension.ts` registers *the
 *   table* rather than a list of names it also wrote out.
 * * **A handler that reaches a mutating method.** M2Db is read-only end to end, and "read-only"
 *   has to mean *unreachable*, not merely unused. Every command's method is a field, so the guard
 *   is a comparison against `src/test/support/protocol-methods.ts` rather than a promise.
 * * **A call the server never advertised.** Extensibility rule 5 makes the handshake's `methods`
 *   list the only authority on what exists; `server_version` gates nothing, here or anywhere else
 *   in this client. {@link runMethodCommand} checks membership before it calls, and reports the
 *   miss as an outcome rather than finding out from an error frame.
 *
 * Two smaller decisions worth stating.
 *
 * **The `when` clause is checked against the table, not trusted.** `package.json` spells its
 * `enablement` and `when` strings out -- a manifest cannot compute anything -- and
 * {@link enablementClause} derives the same string from {@link CommandDefinition.enabledIn}, which
 * is the field {@link isEnabled} reads at invocation. `commands.test.ts` compares the two, so a
 * hand-edited clause that disagreed with the handler fails the suite instead of leaving a command
 * offered in the palette and refusing when run.
 *
 * **A command that has nothing to run against answers; it does not throw.** `enablement` greys a
 * command out and the palette `when` hides it, but neither stops `vscode.commands.executeCommand`
 * from reaching the handler, so a keybinding or another extension can always arrive in a window
 * with no folder open. That is state 3 of the plan's table, and it is an outcome.
 *
 * Nothing here imports `vscode`: the unit tier is plain Mocha under plain Node, where a compiled
 * `require("vscode")` throws `MODULE_NOT_FOUND`. `extension.ts` does the registering.
 */

import { WORKSPACE_SHOW_METHOD, WORKSPACE_VALIDATE_METHOD } from "../activation/detect";
import { WorkbenchState, WorkspaceService } from "../activation/workbench";
import { JsonObject } from "../protocol/framing";
import { Notifier, messageOf } from "../service/process";

/** The context key the window publishes its Workbench state under, and every `when` clause reads. */
export const STATE_CONTEXT_KEY = "xavet.state";

/** The prefix VS Code shows before every title in the Command Palette. */
export const COMMAND_CATEGORY = "XAVET";

/** Which state the window is in, as the `when` clauses and the enablement predicate see it. */
export type WorkbenchStateKind = WorkbenchState["kind"];

/**
 * Every state a window can be in.
 *
 * Built from a `Record` keyed by {@link WorkbenchStateKind} rather than typed as an array of them,
 * and that is the whole point: `readonly WorkbenchStateKind[]` is satisfied by any *subset*, so a
 * fifth `WorkbenchState` member added to `workbench.ts` would have typechecked while quietly being
 * folded into "not ready". A `Record` will not compile until the new state is named here, which is
 * the drift this constant exists to catch.
 */
const WORKBENCH_STATES: Record<WorkbenchStateKind, true> = Object.freeze({
  inactive: true,
  "trust-required": true,
  "no-workspace": true,
  ready: true,
});

/** Every state a window can be in, in a form a test can walk. */
export const WORKBENCH_STATE_KINDS: readonly WorkbenchStateKind[] = Object.freeze(
  Object.keys(WORKBENCH_STATES) as WorkbenchStateKind[],
);

/** What a window with no Workbench started yet is told, since a command can still arrive. */
export const NOT_ACTIVE_MESSAGE =
  "The XAVET Assessor Workbench has not started in this window yet, so there is nothing to show.";

/**
 * One workspace, in exactly as much of `WorkspaceSession`'s shape as a command reads.
 *
 * Narrow on purpose, and structural: `WorkspaceSession` satisfies it without knowing this module
 * exists, and a test satisfies it with an object literal and no child process anywhere.
 */
export interface CommandWorkspace {
  /** Absolute and already resolved -- exactly what goes on the wire (protocol §3.2). */
  readonly root: string;
  /** This workspace's service, started on first ask. May throw when there is no executable. */
  service(): WorkspaceService;
}

/** What one workspace answered, or why it did not. */
export interface WorkspaceAnswer {
  readonly root: string;
  readonly kind: "answered" | "unsupported" | "failed";
  /** The service `Result` verbatim, or `null` when there was no answer to carry. */
  readonly result: JsonObject | null;
  /** Why there was no answer, or `null` when there was one. */
  readonly message: string | null;
}

/** What running a command came to. Never an exception; a command that throws is a broken editor. */
export type CommandOutcome =
  | { readonly kind: "unavailable"; readonly message: string }
  | {
      readonly kind: "answered";
      readonly method: string;
      readonly answers: readonly WorkspaceAnswer[];
    }
  | { readonly kind: "refreshed"; readonly roots: readonly string[] };

/** Everything a handler runs over. `extension.ts` builds all three from the live Workbench. */
export interface CommandContext {
  /** The window's state, read at invocation rather than captured at registration. */
  state(): WorkbenchState;
  /** Where an outcome is reported. The same `(level, message)` port the rest of this plan uses. */
  notify: Notifier;
  /** Ask the views to re-read. Tasks 6-8 wire the providers' refresh here. */
  refresh(roots: readonly string[]): void;
}

/** One contributed command: what the manifest declares and what running it does. */
export interface CommandDefinition {
  /** The contributed id, and the only name `executeCommand` knows. */
  readonly id: string;
  /** The title shown after {@link COMMAND_CATEGORY} in the palette. */
  readonly title: string;
  /** Always {@link COMMAND_CATEGORY}; a field rather than an assumption so the guard can read it. */
  readonly category: string;
  /** The protocol method this command reaches, or `null` when it reaches none. */
  readonly method: string | null;
  /** The states this command is offered in. {@link enablementClause} is built from it. */
  readonly enabledIn: readonly WorkbenchStateKind[];
  /** Run it. Resolves with an outcome for every path, including the ones that failed. */
  run(context: CommandContext): Promise<CommandOutcome>;
}

/** The `enablement` / `when` string for one command, derived from the states it is offered in. */
export function enablementClause(command: CommandDefinition): string {
  return command.enabledIn.map((kind) => `${STATE_CONTEXT_KEY} == ${kind}`).join(" || ");
}

/** Whether `command` is offered in a window whose state is `kind`. */
export function isEnabled(command: CommandDefinition, kind: WorkbenchStateKind): boolean {
  return command.enabledIn.includes(kind);
}

/** The command with `id`, or `undefined`. */
export function commandById(id: string): CommandDefinition | undefined {
  return COMMANDS.find((command) => command.id === id);
}

/**
 * What a command says when the window has nothing for it to run against.
 *
 * The state's own message wherever it has one, so the sentence the user reads from a command is the
 * sentence they already read from the Workbench: two wordings for one condition is how a user ends
 * up believing there are two conditions.
 */
function unavailable(
  state: Exclude<WorkbenchState, { kind: "ready" }>,
  notify: Notifier,
): CommandOutcome {
  const message = state.kind === "inactive" ? NOT_ACTIVE_MESSAGE : state.message;
  notify("warning", message);
  return { kind: "unavailable", message };
}

/** The workspaces a command runs over, which is every one the window holds. */
function workspacesOf(state: WorkbenchState): readonly CommandWorkspace[] {
  return state.kind === "ready" ? state.sessions : [];
}

/**
 * Ask one workspace for one method.
 *
 * The handshake first, because the capability list does not exist before it; the membership check
 * second, because rule 5 makes the advertised list the only authority; the call last. Every failure
 * on the way is this workspace's answer rather than the command's exception -- a multi-root window
 * where one folder has no service must still show the other.
 */
async function ask(
  workspace: CommandWorkspace,
  method: string,
  notify: Notifier,
): Promise<WorkspaceAnswer> {
  try {
    const service = workspace.service();
    await service.start();
    if (!service.supports(method)) {
      const message =
        `the XAVET service for ${workspace.root} did not advertise ${JSON.stringify(method)}, ` +
        "so this window will not call it";
      notify("warning", message);
      return { root: workspace.root, kind: "unsupported", result: null, message };
    }
    const result = await service.call(method);
    // Said out loud, and this is the point of the command rather than an afterthought: a palette
    // entry that makes a real round trip and reports nothing on success is indistinguishable from
    // one that is broken. `info` keeps it in the output channel beside the answer's own trace,
    // where the assessor reads the transcript, rather than interrupting with a popup per folder.
    notify("info", `${method} answered for ${workspace.root}: ${describeResult(result)}`);
    return { root: workspace.root, kind: "answered", result, message: null };
  } catch (cause: unknown) {
    const message = messageOf(cause);
    notify("error", `${method} failed for ${workspace.root}: ${message}`);
    return { root: workspace.root, kind: "failed", result: null, message };
  }
}

/**
 * One line saying what a `Result` came to: its verdict and its issue codes, nothing invented.
 *
 * The whole tree belongs in the views, which show it; what a command owes is confirmation that the
 * round trip happened and how it turned out. Read off the reply structurally rather than by
 * `JSON.stringify`, so a `Result` carrying a large `data` does not fill the output channel.
 */
function describeResult(result: JsonObject): string {
  const ok: unknown = result["ok"];
  const issues: unknown = result["issues"];
  const codes = Array.isArray(issues)
    ? issues
        .map((issue: unknown) =>
          typeof issue === "object" && issue !== null
            ? String((issue as Record<string, unknown>)["code"])
            : "?",
        )
        .join(", ")
    : "";
  const verdict = ok === true ? "ok" : "not ok";
  return codes === "" ? verdict : `${verdict} (${codes})`;
}

/** Run one method over every workspace the window holds, in order. */
async function runMethodCommand(method: string, context: CommandContext): Promise<CommandOutcome> {
  const state = context.state();
  if (state.kind !== "ready") {
    return unavailable(state, context.notify);
  }
  const answers: WorkspaceAnswer[] = [];
  // Sequential rather than concurrent: each workspace owns a separate service process, but the
  // notices they produce are read as a transcript, and interleaved ones describe no workspace.
  for (const workspace of workspacesOf(state)) {
    answers.push(await ask(workspace, method, context.notify));
  }
  return { kind: "answered", method, answers };
}

/** One command that calls a read-only protocol method for every open workspace. */
function methodCommand(
  id: string,
  title: string,
  method: string,
): CommandDefinition {
  return {
    id,
    title,
    category: COMMAND_CATEGORY,
    method,
    enabledIn: ["ready"],
    run: async (context) => runMethodCommand(method, context),
  };
}

/**
 * The three commands M2Db-2 contributes.
 *
 * All read-only, and deliberately few: the four views are the Workbench's surface, and a command
 * exists here only where a user needs to reach something a view cannot offer by itself. The
 * confirm/freeze workflow and everything else that would change a workspace is M2Dc.
 */
export const COMMANDS: readonly CommandDefinition[] = Object.freeze([
  methodCommand("xavet.showWorkspace", "Show Workspace", WORKSPACE_SHOW_METHOD),
  methodCommand("xavet.validateWorkspace", "Validate Workspace", WORKSPACE_VALIDATE_METHOD),
  {
    id: "xavet.refresh",
    title: "Refresh",
    category: COMMAND_CATEGORY,
    // No method of its own: refreshing re-reads what the views already ask for, and a sixth method
    // name here would be this client inventing protocol surface.
    method: null,
    enabledIn: ["ready"],
    run: async (context): Promise<CommandOutcome> => {
      const state = context.state();
      if (state.kind !== "ready") {
        return unavailable(state, context.notify);
      }
      const roots = workspacesOf(state).map((workspace) => workspace.root);
      context.refresh(roots);
      return { kind: "refreshed", roots };
    },
  },
]);
