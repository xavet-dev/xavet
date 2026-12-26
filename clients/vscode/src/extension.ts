/**
 * The extension entry point -- **the only module in this package that may import `vscode`**.
 *
 * That rule is not stylistic. `npm test` runs plain Mocha under plain Node, where `vscode` is not an
 * npm package at all (`@types/vscode` ships types and no runtime), so a compiled `require("vscode")`
 * throws `MODULE_NOT_FOUND`. Every other module this plan adds is therefore a pure function over an
 * injected port, and this file is where those ports are constructed from the real API.
 * `activation.test.ts` pins the rule with a source scan over everything that ships.
 *
 * So this file holds no decisions. The trust gate is `activation/trust.ts`, root resolution and
 * workspace detection are `activation/detect.ts`, the composition is `activation/workbench.ts`, what
 * may be executed is `service/resolve.ts` and how it is owned is `service/process.ts`. What is left
 * here is adaptation, and it is worth being explicit about the two places where the adaptation is
 * the interesting part:
 *
 * * **`inspect()`, not `get()`.** Decision 5 says a *workspace* may not choose the executable the
 *   Workbench spawns, and `inspect()` is the only API that keeps a user value and a workspace value
 *   apart. Every other accessor returns the effective value, which cannot answer "did the workspace
 *   try?" -- and reporting the attempt is half of what the setting's `"scope": "machine"` promises.
 * * **`realpathSync.native` once per folder.** Protocol §3.2 resolves nothing server-side and
 *   *answers* a relative root against its own working directory, so absoluteness is this client's
 *   obligation; and because `fsPath` is already absolute, the case that matters is a symlink. The
 *   fallback for a path that does not exist is `path.resolve`, which is what the plan asks for.
 *
 * All four views are registered here, and so are the read-only artifact documents behind the plan
 * panel. The registrar below sets the context key their `when` clauses read and adapts each pure
 * provider to a `TreeDataProvider`; in an untrusted window it never runs at all, which is what
 * "registers no view" means -- and the documents, registered alongside the views, are unreachable
 * in that window for the same reason. They are registered as a `TextDocumentContentProvider`,
 * which the editor offers no way to save, rather than as anything that could be written back to.
 * The contributed *commands* are registered unconditionally and driven from `commands/table.ts`: a
 * command is not a view, and one whose id is in the manifest but sometimes has no handler is a
 * promise the extension breaks in exactly the window where the user needs an explanation.
 */

import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import { FolderList, RealPath } from "./activation/detect";
import { Disposable, TrustFlag } from "./activation/trust";
import { WindowWorkbench } from "./activation/window";
import {
  ServiceProvider,
  ViewRegistrar,
  Workbench,
  WorkbenchState,
  WorkspaceSession,
  unavailableServices,
} from "./activation/workbench";
import { COMMANDS, CommandContext, STATE_CONTEXT_KEY } from "./commands/table";
import { noticeRouter } from "./service/notices";
import { findOnPath } from "./service/pathLookup";
import { NoticeLevel, Notifier, ServiceProcessPool } from "./service/process";
import {
  ConfigurationValues,
  ServiceResolution,
  affectsServiceResolution,
  inspectConfiguration,
  resolveServiceCommand,
  sameServiceResolution,
} from "./service/resolve";
import { ArtifactDocumentProvider } from "./views/artifactDocuments";
import { ARTIFACT_URI_SCHEME } from "./views/artifactUri";
import { INTAKE_VIEW_ID, IntakeViewProvider } from "./views/intakeView";
import { ViewNode } from "./views/model";
import { PLAN_VIEW_ID, PlanViewProvider } from "./views/planView";
import { SCOPE_VIEW_ID, ScopeViewProvider } from "./views/scopeView";
import { WORKSPACE_VIEW_ID, WorkspaceViewProvider } from "./views/workspaceView";

/** The output channel's name, and the label the user sees in the Output view's picker. */
const OUTPUT_CHANNEL_NAME = "XAVET Assessor Workbench";

/**
 * What this window is doing, as another extension -- and the Extension Host suite -- can read it.
 *
 * Returned from {@link activate}, which is the ordinary way a VS Code extension exposes anything;
 * `vscode.extensions.getExtension(id).exports` is the other end. It exists because the editor
 * offers no way to ask which `TreeDataProvider`s are registered, which folders a window resolved,
 * or which child processes it owns -- and M2Db-2's Task 10 has to assert all three inside a real
 * host. Every member is a projection of state `activation/workbench.ts` already holds; nothing here
 * is computed for the benefit of a test, and nothing here can mutate an assessment.
 */
export interface WorkbenchApi {
  /** The window's state, exactly as the `xavet.state` context key reports it. */
  readonly state: WorkbenchState["kind"];
  /** The view ids that currently have a provider registered. Empty in an untrusted window. */
  readonly views: readonly string[];
  /** The resolved absolute roots this window holds, in folder order (protocol §3.2). */
  readonly roots: readonly string[];
  /** The process ids of the service processes this window owns, if any have been started. */
  readonly servicePids: readonly number[];
  /** One view's top-level nodes, after re-reading its methods. */
  nodes(viewId: string): Promise<readonly ViewNode[]>;
  /** The teardown a closing window runs, reachable from a caller that must survive it. */
  shutdown(): Promise<void>;
}

/**
 * The window's Workbench, held so `deactivate()` has something to tear down.
 *
 * A holder rather than a bare `Workbench | null`: a folder change rebuilds it, VS Code delivers
 * those changes one after another with no regard for the seconds a teardown takes, and two
 * rebuilds in flight would leave a second set of view registrations and a second set of service
 * processes behind. `activation/window.ts` owns that rule and is testable without an editor.
 */
let workbench: WindowWorkbench<Workbench> | null = null;

/**
 * The **live** build's service pool, when one could be built -- the only place its pids are knowable.
 *
 * Reassigned by every build rather than captured at activation, because a rebuild closes the pool it
 * inherited and resolves a new one: a captured reference would leave `api.servicePids` describing a
 * pool that is closed and empty while the window's real children ran under its replacement.
 */
let servicePool: ServiceProcessPool | null = null;

/**
 * What the live build resolved, or `null` for a window that never resolved anything.
 *
 * `null` is a state, not an absence: a window that is untrusted or holds no usable folder never
 * calls the provider factory, and the configuration listener reads that as "nothing here depends on
 * the resolution" rather than as "the resolution changed".
 *
 * `affectsConfiguration` cannot answer that: it reports that one of the two settings changed
 * *somewhere*, including at workspace or folder scope, where the resolver reads the value and
 * discards it. Comparing the resolutions is what turns "a setting the resolver reads changed" into
 * "the resolver would answer differently", which is the only one of the two worth a teardown.
 */
let heldResolution: ServiceResolution | null = null;

/** Called by VS Code once the window has finished starting up. */
export function activate(context: vscode.ExtensionContext): WorkbenchApi {
  const output = vscode.window.createOutputChannel(OUTPUT_CHANNEL_NAME);
  context.subscriptions.push(output);
  const notify = notifier(output);

  const refreshers = new Refreshers();
  // Built once and reused by every build, because it carries the one piece of state that has to
  // outlive a Workbench: the artifact URIs the outgoing window announced (see `registerViews`).
  const register = registerViews(notify, refreshers);
  const build = (): Workbench => {
    // Cleared per build, because the provider factory below is no longer called by every one of
    // them: a rebuild that lands on `no-workspace` -- the last folder removed -- resolves nothing,
    // and leaving the previous build's pool and resolution behind would make `api.servicePids`
    // and the configuration listener describe a window that no longer exists.
    servicePool = null;
    heldResolution = null;
    return new Workbench({
      trust: trustFlag(),
      // Re-read on every build rather than captured once: in an already multi-root window VS Code
      // does not restart the extension host when a folder is added or removed, so a captured list
      // would describe the previous window for the rest of the session.
      folders: vscode.workspace.workspaceFolders as FolderList | undefined,
      realpath: resolveRealPath,
      // A factory, called by `Workbench.start()` only once the window has passed the trust gate and
      // turned out to hold a usable folder. Two reasons, and they are different reasons. It is
      // deferred because `onStartupFinished` activates this extension in *every* window: resolving
      // eagerly raised the "no executable" error in windows with no folder and in untrusted ones,
      // where the manifest promises the Workbench does nothing. And it is re-resolved per *build*,
      // rather than captured once, because a folder added to an already multi-root window carries
      // settings that were never inspected, and a user who followed the unresolved message's
      // instruction to set `xavet.servicePath` has changed the answer. Each build gets its own
      // pool; the previous one was closed by the teardown above it.
      services: () => serviceProvider(notify),
      registerViews: register,
      notify,
      announce: (state: WorkbenchState): void => announce(state, notify),
    });
  };

  const held = new WindowWorkbench({ build, notify });
  workbench = held;
  // Disposal is registered before the first state is computed, so a failure while starting still
  // leaves the window with something that stops whatever it managed to start -- and it is *one*
  // subscription for the window's whole life, rather than one more for every folder change.
  context.subscriptions.push({ dispose: () => void held.dispose() });

  // Before the first state is computed, and unconditionally -- including in an untrusted window.
  // A command is not a view: it is registered, greyed out by its `enablement`, and answers with a
  // state if something invokes it anyway. Registering them only once the window turned out to be
  // ready would make every id in the manifest a promise the extension sometimes breaks.
  registerCommands(context, notify, refreshers);

  // A folder added or removed after activation is a different set of workspaces. VS Code does not
  // restart the extension host for that in an already multi-root window, so without this the views,
  // `api.roots` and the `xavet.state` key would keep describing the previous folder set: a newly
  // added assessment workspace would be invisible and a removed one's service process would outlive
  // the folder. The Workbench is rebuilt, exactly as a trust grant re-runs `start()`.
  context.subscriptions.push(
    vscode.workspace.onDidChangeWorkspaceFolders(() => {
      // Serialized by the holder: adding two folders through the picker is two events, and a
      // teardown waits out every service child's shutdown grace, so the second event routinely
      // arrives while the first rebuild is still running.
      void held.rebuild();
    }),
  );

  // The other half of the same rule, and the one the unresolved message depends on. That message
  // tells the user to set `xavet.servicePath` or `xavet.pythonPath` in their user settings; without
  // this the setting changes nothing at all for the window's whole life, and neither `xavet.refresh`
  // nor anything else could recover it -- an error whose prescribed recovery does not work. A
  // rebuild is the same teardown-and-resolve a folder change runs, serialized on the same chain.
  context.subscriptions.push(
    vscode.workspace.onDidChangeConfiguration((event: vscode.ConfigurationChangeEvent) => {
      if (!affectsServiceResolution((section: string) => event.affectsConfiguration(section))) {
        return;
      }
      // Resolved first, and rebuilt only if the answer changed. `affectsConfiguration` is
      // scope-blind: it fires for a `machine`-scoped value written by the *workspace* exactly as it
      // does for the user-level one, and a workspace value is read and discarded -- so the common
      // case of this event is a change that provably resolves to the same command. Rebuilding on it
      // would let SUT-derived content drive the window into a teardown-and-respawn cycle by writing
      // `.vscode/settings.json`, and would tear the window down twice for one folder added with a
      // `xavet.*` value in it (this event and `onDidChangeWorkspaceFolders` both fire).
      // A window that built no provider -- untrusted, or holding no usable folder -- resolved
      // nothing and shows nothing that depends on the answer. Re-resolving for it would be a PATH
      // scan and a notice about a workspace value in a window that reads none, and a rebuild that
      // could only arrive at the same state it is already in.
      if (heldResolution === null) {
        return;
      }
      const resolution = currentResolution();
      if (sameServiceResolution(heldResolution, resolution)) {
        // The attempt is still worth reporting -- a value that has just appeared is new information
        // even though it changed nothing -- and the notice router is what keeps it to one popup.
        for (const notice of resolution.notices) {
          notify(notice.level, notice.message);
        }
        return;
      }
      void held.rebuild();
    }),
  );

  held.open();
  return workbenchApi(refreshers);
}

/** The window's state as {@link WorkbenchApi}, read live rather than captured at activation. */
function workbenchApi(refreshers: Refreshers): WorkbenchApi {
  return {
    get state(): WorkbenchState["kind"] {
      return workbench?.current?.state.kind ?? "inactive";
    },
    get views(): readonly string[] {
      return refreshers.viewIds;
    },
    get roots(): readonly string[] {
      return (workbench?.current?.sessions ?? []).map((session) => session.root);
    },
    get servicePids(): readonly number[] {
      // The pool's own read-only view: asking it *for* a workspace is what creates one, so this
      // cannot go through `forWorkspace` and stay an observation.
      return servicePool?.pids ?? [];
    },
    async nodes(viewId: string): Promise<readonly ViewNode[]> {
      const provider = refreshers.get(viewId);
      if (provider === undefined) {
        return [];
      }
      await provider.refresh();
      return provider.getChildren();
    },
    async shutdown(): Promise<void> {
      await deactivate();
    },
  };
}

/** Called by VS Code when the extension is unloaded. */
export function deactivate(): Thenable<void> | undefined {
  const active = workbench;
  workbench = null;
  // The pool itself is emptied by `Workbench.dispose()`; forgetting it here is what keeps a second
  // activation from reporting the previous window's processes. The resolution goes with it, so a
  // second activation compares against what *it* resolved rather than against a closed window's.
  servicePool = null;
  heldResolution = null;
  return active?.dispose();
}

/**
 * The `Notifier` port over an output channel, with the two levels that also deserve a popup.
 *
 * Everything goes to the channel, because the service's stderr does and a log with holes in it is
 * worse than no log. A warning or an error additionally surfaces once, because "the Workbench is
 * doing nothing and the reason is in a panel you have not opened" is the failure mode the plan's
 * "says so plainly" is written against.
 */
function notifier(output: vscode.OutputChannel): Notifier {
  // The policy -- what pops, how often, and what is said when the budget runs out -- is
  // `service/notices.ts`, so it can be unit-tested; what is left here is the two real sinks.
  return noticeRouter({
    log: (level: NoticeLevel, message: string): void => {
      output.appendLine(`[${level}] ${message}`);
    },
    popUp: (level: "warning" | "error", message: string): void => {
      if (level === "warning") {
        void vscode.window.showWarningMessage(message);
      } else {
        void vscode.window.showErrorMessage(message);
      }
    },
  });
}

/** `workspace.isTrusted` and `onDidGrantWorkspaceTrust`, and nothing else the gate could reach. */
function trustFlag(): TrustFlag {
  return {
    get isTrusted(): boolean {
      return vscode.workspace.isTrusted;
    },
    onDidGrantTrust(listener: () => void): Disposable {
      return vscode.workspace.onDidGrantWorkspaceTrust(listener);
    },
  };
}

/**
 * Follow a folder to its real path, once.
 *
 * `realpathSync.native` is the resolution the CLI's `Path.resolve()` would also arrive at for an
 * existing tree; `path.resolve` is the fallback for a folder that does not exist yet, which is the
 * case the plan calls out. Neither ever returns a relative path, and `detect.ts` checks anyway.
 */
const resolveRealPath: RealPath = (candidate: string): string => {
  try {
    return fs.realpathSync.native(candidate);
  } catch {
    return path.resolve(candidate);
  }
};

/**
 * The service provider for this build of the window's Workbench: a pool, or an explanation.
 *
 * Called by `Workbench.start()`, not by `build()`, and only after the trust gate and the folder
 * list have both let the window through -- so this function, and the error notification an
 * unresolvable executable earns, are reached only in a window that would have used a service.
 *
 * Resolution runs per *build* rather than once per activation, and the two reasons are the two
 * things a window can change under it. A folder added to an already multi-root window brings
 * settings that were never inspected -- the folder-scoped `xavet.servicePath` notice could
 * otherwise only ever fire for folders open at `onStartupFinished`. And the message an unresolved
 * window shows tells the user to set a setting, which is a lie unless setting it re-resolves; the
 * `onDidChangeConfiguration` subscription in {@link activate} is what turns that instruction into a
 * recovery, and this is what it re-runs. Resolution is cheap -- two `inspect()` reads and, at
 * worst, a `PATH` scan -- and its notices are deduplicated by the notice router.
 *
 * Each call builds a **new** pool, never reusing the previous one: `ServiceProcessPool.dispose()`
 * closes a pool for good, precisely so a read still in flight during a teardown cannot spawn a
 * child into it that nothing will ever own. The *spawning* stays lazy: the pool creates a process
 * only when a workspace asks for one.
 */
function serviceProvider(notify: Notifier): ServiceProvider {
  const resolution = currentResolution();
  heldResolution = resolution;
  for (const notice of resolution.notices) {
    notify(notice.level, notice.message);
  }
  if (resolution.kind === "unresolved") {
    notify("error", resolution.message);
    servicePool = null;
    return unavailableServices(resolution.message);
  }
  servicePool = new ServiceProcessPool({ command: resolution.command, notify });
  return servicePool;
}

/** One resolution over the editor as it is right now; pure apart from the two reads it makes. */
function currentResolution(): ServiceResolution {
  return resolveServiceCommand({ configuration: inspectSetting, lookUpOnPath: findOnPath });
}

/**
 * One setting, with its user value, its workspace value and its folder values kept apart.
 *
 * The whole point of `inspect()`: `get()` would hand back the effective value, and the security
 * claim this extension makes is precisely about the value it declines to use.
 *
 * The *scoped* reads are the other half, and the half that is easy to leave out: VS Code populates
 * `inspect().workspaceFolderValue` only when the configuration was obtained for a **resource**, so
 * an unscoped `getConfiguration(namespace)` reports no folder-scoped attempt in any window --
 * including the multi-root window that is the only place the scope exists. The collection itself
 * is `service/resolve.ts`'s pure {@link inspectConfiguration}, where a test can reach it; what
 * happens here is the two real calls.
 */
function inspectSetting(section: string): ConfigurationValues {
  return inspectConfiguration<vscode.Uri>(section, {
    folders: (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri),
    inspect: (namespace: string, key: string, scope?: vscode.Uri) =>
      vscode.workspace.getConfiguration(namespace, scope).inspect<string>(key),
  });
}

/**
 * Register whatever the window shows for its workspaces.
 *
 * One `TreeDataProvider` per contributed view, each over the same pure view models. What this
 * function owns is the adaptation and the context key their `when` clauses read; the registrar runs
 * on the ready path and on no other, which is exactly the shape the untrusted path is asserted never
 * to reach.
 */
function registerViews(notify: Notifier, refreshers: Refreshers): ViewRegistrar {
  // The one piece of state that outlives a Workbench, which is why this factory is called once per
  // *activation* and its result reused by every build. A rebuild disposes the artifact document
  // provider and builds a fresh one over a fresh plan view; a URI belonging to a folder the rebuild
  // removed would then be announced by nobody, and an editor showing that artifact would keep its
  // first-read text beside a window that no longer holds the workspace. Carrying the outgoing
  // provider's announcements into the incoming one is what invalidates it.
  let announcedArtifacts: readonly string[] = [];
  return (sessions: readonly WorkspaceSession[]): Disposable => {
    // Nothing is published here. `Workbench.start()` announces the state it settled on -- on every
    // path and on every re-start, including the one a trust grant or a folder change runs -- so the
    // `xavet.state` key follows the Workbench rather than following whichever branch remembered to
    // publish. What this registrar owns is the views, and their disposal publishing `inactive`.
    //
    // One provider per contributed view, each over the same sessions and each lazy in the same
    // way: a window whose owner opens only the Workspace panel never asks intake or scope for
    // anything, so it never pays for the reads they would make.
    const plan = new PlanViewProvider(sessions);
    // One array of pairs rather than two kept in positional agreement: a mis-ordered edit in either
    // of the two would have registered a provider against the wrong view id, silently.
    const views: readonly (readonly [string, NodeProvider])[] = [
      [WORKSPACE_VIEW_ID, new WorkspaceViewProvider(sessions)],
      [INTAKE_VIEW_ID, new IntakeViewProvider(sessions)],
      [SCOPE_VIEW_ID, new ScopeViewProvider(sessions)],
      [PLAN_VIEW_ID, plan],
    ];
    const registrations = views.map(([viewId, provider]) => treeView(viewId, provider));
    for (const [viewId, provider] of views) {
      refreshers.add(viewId, provider);
    }

    // The read-only artifact documents (Task 9), over the reading the plan view already made. A
    // `TextDocumentContentProvider` is read-only by construction -- the editor offers no save for
    // one -- which is why this is the registration and a `FileSystemProvider` is not.
    //
    // `onDidChange` is the half that is easy to leave out and expensive to leave out: VS Code
    // re-requests a virtual document's text only when the provider says that URI changed. See
    // `views/artifactDocuments.ts`'s header for what the provider announces and why.
    const artifacts = new ArtifactDocumentProvider(plan, announcedArtifacts);
    const artifactChanged = new vscode.EventEmitter<vscode.Uri>();
    const artifactSubscription = artifacts.onDidChange((uri: string) =>
      artifactChanged.fire(vscode.Uri.parse(uri)),
    );
    registrations.push(
      vscode.workspace.registerTextDocumentContentProvider(ARTIFACT_URI_SCHEME, {
        onDidChange: artifactChanged.event,
        provideTextDocumentContent(uri: vscode.Uri): string {
          return artifacts.provideTextDocumentContent(uri.toString());
        },
      }),
      { dispose: (): void => artifactSubscription.dispose() },
      { dispose: (): void => artifacts.dispose() },
      artifactChanged,
    );

    notify(
      "info",
      `XAVET Assessor Workbench ready for ${String(sessions.length)} workspace folder(s): ` +
        sessions.map((session) => session.root).join(", "),
    );
    return {
      dispose: (): void => {
        // Read before anything is torn down: these are the URIs an open editor may still be
        // showing, and the provider the next build creates needs them to be able to invalidate one
        // whose workspace this window no longer holds.
        announcedArtifacts = artifacts.announcedUris;
        for (const [viewId] of views) {
          refreshers.remove(viewId);
        }
        for (const registration of registrations) {
          registration.dispose();
        }
        publishState("inactive");
      },
    };
  };
}

/** As much of a pure view provider as the adapter below needs; every view in this plan has it. */
interface NodeProvider {
  getChildren(node?: ViewNode): readonly ViewNode[];
  onDidChange(listener: () => void): Disposable;
  refresh(roots?: readonly string[]): Promise<void>;
}

/**
 * Adapt a pure node provider to VS Code's `TreeDataProvider`, and register it.
 *
 * Two things here are decisions rather than boilerplate.
 *
 * **The first read happens when the view is first asked, not when it is registered.** VS Code calls
 * `getChildren` only once a view becomes visible, so deferring the read to that call is what keeps
 * "no service process until a view actually needs one" true of the shipped extension and not merely
 * of `Workbench`. A window whose owner never opens the Workbench costs no Python process.
 *
 * **`ViewNode.id` becomes `TreeItem.id`.** The ids are stable across refreshes by construction --
 * they are built from the resolved root and the service's own keys -- so the editor keeps the
 * assessor's expansion state instead of collapsing the tree under them on every refresh.
 */
function treeView(viewId: string, provider: NodeProvider): vscode.Disposable {
  const changed = new vscode.EventEmitter<ViewNode | undefined>();
  const subscription = provider.onDidChange(() => changed.fire(undefined));
  let firstRead: Promise<void> | null = null;

  const adapter: vscode.TreeDataProvider<ViewNode> = {
    onDidChangeTreeData: changed.event,
    getTreeItem(node: ViewNode): vscode.TreeItem {
      const item = new vscode.TreeItem(
        node.label,
        node.children.length > 0
          ? vscode.TreeItemCollapsibleState.Collapsed
          : vscode.TreeItemCollapsibleState.None,
      );
      item.id = node.id;
      item.description = node.description;
      item.tooltip = node.tooltip === "" ? undefined : node.tooltip;
      // The node's own kind, so a future `menus.view/item/context` `when` clause can name it. No
      // such menu exists in M2Db: every contributed command here is read-only and window-wide.
      item.contextValue = node.kind;
      if (node.open !== undefined) {
        // `vscode.open` is the editor's own built-in, so opening an artifact contributes no
        // command of its own: the manifest's command list stays exactly what `commands/table.ts`
        // declares, and there is no id here without a handler behind it.
        item.command = {
          command: "vscode.open",
          title: "Open Artifact",
          arguments: [vscode.Uri.parse(node.open)],
        };
      }
      return item;
    },
    async getChildren(node?: ViewNode): Promise<ViewNode[]> {
      if (node === undefined) {
        firstRead ??= provider.refresh();
        await firstRead;
      }
      return [...provider.getChildren(node)];
    },
  };

  const registration = vscode.window.registerTreeDataProvider(viewId, adapter);
  return {
    dispose: (): void => {
      registration.dispose();
      subscription.dispose();
      changed.dispose();
    },
  };
}

/**
 * The view providers a Refresh reaches, held apart from the views themselves.
 *
 * `commands/table.ts` exposes `refresh(roots)` on its `CommandContext`, and the commands are
 * registered *before* the first state is computed -- deliberately, so an id in the manifest always
 * has a handler. The providers, by contrast, exist only on the ready path and are replaced whenever
 * a trust grant re-runs `start()`. This little registry is what lets the two have different
 * lifetimes without either one holding a stale reference to the other.
 */
class Refreshers {
  /** Keyed by view id, so the registry also answers *which* views a window has registered. */
  private readonly providers = new Map<string, NodeProvider>();

  add(viewId: string, provider: NodeProvider): void {
    this.providers.set(viewId, provider);
  }

  remove(viewId: string): void {
    this.providers.delete(viewId);
  }

  /** The provider registered for `viewId`, or `undefined` when this window registered none. */
  get(viewId: string): NodeProvider | undefined {
    return this.providers.get(viewId);
  }

  /** The view ids that currently have a provider. Empty is exactly "no view was registered". */
  get viewIds(): readonly string[] {
    return [...this.providers.keys()];
  }

  /** Re-read `roots` in every registered provider. Failures are the providers' own to report. */
  refresh(roots: readonly string[]): void {
    for (const provider of this.providers.values()) {
      void provider.refresh(roots);
    }
  }

  /** Whether anything is registered, which is what a Refresh with nothing to do looks like. */
  get empty(): boolean {
    return this.providers.size === 0;
  }
}

/**
 * Register every contributed command, over the table rather than by name.
 *
 * The table is the single home of the ids, titles, enablement clauses and handlers; a loop over it
 * is what makes "the manifest and the handlers are the same set" a property rather than two lists
 * somebody keeps in step by hand. The state is read at *invocation*, not captured here, so a
 * command registered in an untrusted window answers correctly once trust is granted.
 */
function registerCommands(
  context: vscode.ExtensionContext,
  notify: Notifier,
  refreshers: Refreshers,
): void {
  const commands: CommandContext = {
    // Read through the module-level Workbench rather than a captured one: a folder change replaces
    // it, and a captured reference would leave every command answering for the previous window.
    state: () => workbench?.current?.state ?? { kind: "inactive" },
    notify,
    refresh: (roots: readonly string[]): void => {
      // The view providers hang their `onDidChangeTreeData` off this, through the registry. A window
      // where no view has been registered yet has nothing to re-read, and saying so is better than a
      // command that silently does nothing.
      if (refreshers.empty) {
        notify("info", `XAVET Assessor Workbench has no view to refresh for ${roots.join(", ")}`);
        return;
      }
      refreshers.refresh(roots);
    },
  };
  for (const command of COMMANDS) {
    context.subscriptions.push(
      vscode.commands.registerCommand(command.id, async () => command.run(commands)),
    );
  }
}

/** Publish the window's state as the context key every `when` clause reads. */
function publishState(kind: WorkbenchState["kind"]): void {
  void vscode.commands.executeCommand("setContext", STATE_CONTEXT_KEY, kind);
}

/**
 * Publish the state as a context key and say what it means.
 *
 * Called by `Workbench.start()` through the `announce` port, so it runs on *every* path that
 * settles a state -- activation, a trust grant, a folder change -- rather than only on the one the
 * caller happened to hold. A window that became `no-workspace` after a trust grant used to keep
 * publishing `trust-required` and say nothing at all.
 */
function announce(state: WorkbenchState, notify: Notifier): void {
  publishState(state.kind);
  if (state.kind === "no-workspace") {
    notify("info", state.message);
  }
  // `trust-required` has already been reported by the gate itself, and `ready` by the registrar.
}
