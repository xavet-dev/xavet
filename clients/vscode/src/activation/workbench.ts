/**
 * What activation actually does, as a pure object over ports (M2Db-2, Task 4).
 *
 * The plan's Solution Overview names `trust.ts` (the trust decision) and `detect.ts` (root
 * resolution and `workspace.show`) and leaves the thing that *composes* them unnamed, with
 * `extension.ts` implied. That would put four of this task's checkboxes -- registers no view, spawns
 * nothing, spawns lazily, disposes on deactivation -- inside the one module the unit tier cannot
 * load, and the plan's own rule is that anything wanting a unit test must not import `vscode`. So
 * the composition lives here and `extension.ts` stays what the plan says it is: port construction
 * and wiring.
 *
 * Three decisions worth stating, because each has an obvious alternative that is worse.
 *
 * **Nothing is spawned by activation itself.** `onStartupFinished` fires in every window, including
 * windows whose owner never opens the Workbench. A service process started there is a Python process
 * per window that nobody asked for and nobody watches. So {@link WorkspaceSession} holds a *root*,
 * not a process, and reaches its provider on the first ask -- which is also why *what the folder is*
 * (`activation/detect.ts`'s `classifyWorkspaceShow`) is decided by the view that needed the reading
 * rather than awaited here: an activation that asked would spawn in every window. Nothing is
 * *resolved* by activation either, for the same reason one layer up -- {@link ServiceProviderFactory}
 * is called only once a window has passed the trust gate and turned out to hold a usable folder, so
 * a machine with no service executable raises its error in the windows that would have used one and
 * in no others.
 *
 * **Trust gates registration, not just calling.** An untrusted window builds no session, so there is
 * no object a later bug could call through; the guard is structural rather than a check somebody has
 * to remember at each call site. What it *does* do is subscribe to the grant, because an extension
 * that needed a reload after the trust prompt would make the prompt feel broken.
 *
 * **One session per folder, keyed by its resolved root.** A multi-root window is several assessment
 * workspaces that share nothing but an editor: one folder failing detection, or having no service at
 * all, must leave the others working.
 */

import { JsonObject } from "../protocol/framing";
import { Notifier } from "../service/process";
import { FolderList, RealPath, ResolvedFolder, resolveWorkspaceRoots } from "./detect";
import { Disposable, TrustFlag, decideTrust, whenTrustGranted } from "./trust";

/**
 * The part of a service process a workspace uses.
 *
 * Narrower than `ServiceProcess` on purpose: this is what makes the whole of activation testable
 * with no child process anywhere, and `ServiceProcess` satisfies it structurally.
 */
export interface WorkspaceService {
  start(): Promise<readonly string[]>;
  supports(method: string): boolean;
  call(method: string, params?: JsonObject): Promise<JsonObject>;
  dispose(): Promise<void>;
}

/** Where a workspace's service comes from. `ServiceProcessPool` satisfies this structurally. */
export interface ServiceProvider {
  forWorkspace(root: string): WorkspaceService;
  closeWorkspace(root: string): Promise<void>;
  dispose(): Promise<void>;
}

/**
 * Where a window that has something to show gets its services from.
 *
 * A **factory**, not a provider, and the difference is what a window with nothing to show does.
 * `onStartupFinished` activates this extension in every window, including windows with no folder
 * and windows that are not trusted -- and building a provider means *resolving the executable*,
 * which reports an unresolvable one as an error notification. A window that registers no view and
 * spawns no process has no business raising that dialog: nothing it shows depends on the answer,
 * and the manifest promises such a window does nothing. So {@link Workbench.start} calls this
 * **after** the trust gate and after the folder list turned out to hold something usable, and a
 * window that never gets that far never resolves anything.
 */
export type ServiceProviderFactory = () => ServiceProvider;

/** Called once, with every workspace the window has, when there is something to show. */
export type ViewRegistrar = (sessions: readonly WorkspaceSession[]) => Disposable;

/**
 * Where the window's state goes once {@link Workbench.start} has settled it.
 *
 * A port rather than the caller reading the return value, because {@link Workbench.start} runs
 * again by itself when trust is granted, and nobody is holding that call: a window that became
 * `no-workspace` after the grant would otherwise keep publishing `trust-required` and stay silent.
 */
export type StateAnnouncer = (state: WorkbenchState) => void;

/** Everything the Workbench runs over. `extension.ts` builds every one of these from the real API. */
export interface WorkbenchPorts {
  readonly trust: TrustFlag;
  readonly folders: FolderList | undefined;
  readonly realpath: RealPath;
  readonly services: ServiceProviderFactory;
  readonly registerViews: ViewRegistrar;
  readonly notify: Notifier;
  readonly announce: StateAnnouncer;
}

/** What the window is currently showing, and the only thing `extension.ts` acts on. */
export type WorkbenchState =
  | { readonly kind: "inactive" }
  | { readonly kind: "trust-required"; readonly message: string }
  | { readonly kind: "no-workspace"; readonly message: string }
  | { readonly kind: "ready"; readonly sessions: readonly WorkspaceSession[] };

/**
 * What every read-only view tells a window that has no folder open.
 *
 * Declared here rather than in `views/model.ts` -- which re-exports it, and is where the views read
 * it from -- because {@link NO_WORKSPACE_MESSAGE} ends with this exact sentence, and a window that
 * said one thing while its panels said another would be two answers to one question. The views
 * already depend on this module; the reverse would be an inversion.
 */
export const NO_WORKSPACE_DESCRIPTION =
  "Open the assessment workspace folder to see its read-only views.";

/** What a window with nothing open is told: the same sentence, with the window's own subject. */
export const NO_WORKSPACE_MESSAGE =
  "The XAVET Assessor Workbench has no folder to show. " + NO_WORKSPACE_DESCRIPTION;

/**
 * One assessment workspace: a resolved root, and the service that answers for it.
 *
 * The service is fetched on first use and the detection is memoized, so a view that asks twice costs
 * one round trip and a window nobody opens the Workbench in costs no process at all.
 */
export class WorkspaceSession {
  /** Absolute and already resolved. Exactly the string that goes on the wire (protocol §3.2). */
  readonly root: string;

  private readonly services: ServiceProvider;
  private spawned_ = false;

  constructor(folder: ResolvedFolder, services: ServiceProvider) {
    this.root = folder.root;
    this.services = services;
  }

  /**
   * Whether this workspace has asked for a service process yet.
   *
   * An observation rather than an API: "activation spawns nothing until a view needs it" is one of
   * this plan's own checkboxes, and reading it here is how a test sees it without a child process.
   */
  get spawned(): boolean {
    return this.spawned_;
  }

  /**
   * This workspace's service.
   *
   * The *provider* owns the one-process-per-root invariant, so this asks it every time rather than
   * memoizing a reference of its own. That is what makes a recoverable failure recoverable: a
   * process whose handshake failed disposes itself, the pool replaces it on the next ask, and a
   * `xavet.refresh` gets a working session -- where a memoized reference would hand back the dead
   * one for the rest of the window's life.
   */
  service(): WorkspaceService {
    this.spawned_ = true;
    return this.services.forWorkspace(this.root);
  }

  /** Stop this workspace's service, if it ever started one. */
  async dispose(): Promise<void> {
    if (!this.spawned_) {
      return;
    }
    this.spawned_ = false;
    await this.services.closeWorkspace(this.root);
  }
}

/** The window's Workbench: the trust gate, the sessions, the registration and the disposal. */
export class Workbench {
  private readonly ports: WorkbenchPorts;
  /**
   * Built on the first `ready`, and never before it -- `null` for a window that never gets there.
   *
   * Memoized rather than built per `start()`: a trust grant re-runs `start()`, and a second
   * provider would mean a second process pool for the same window, the first of which nothing
   * would ever close.
   */
  private services_: ServiceProvider | null = null;
  private state_: WorkbenchState = { kind: "inactive" };
  private sessions_: readonly WorkspaceSession[] = [];
  private views: Disposable | null = null;
  private trustSubscription: Disposable | null = null;
  private disposed = false;

  constructor(ports: WorkbenchPorts) {
    this.ports = ports;
  }

  /** What the window is showing. `inactive` until {@link start} has run. */
  get state(): WorkbenchState {
    return this.state_;
  }

  /** The assessment workspaces this window holds; empty unless the state is `ready`. */
  get sessions(): readonly WorkspaceSession[] {
    return this.sessions_;
  }

  /**
   * Run the gate and, if it opens, build the window's workspaces and register the views.
   *
   * Safe to run twice: a trust grant calls it again, and the previous registration is disposed
   * first so a window cannot end up with two sets of views.
   */
  start(): WorkbenchState {
    if (this.disposed) {
      throw new Error("this Workbench has been disposed and cannot be started again");
    }
    this.unregisterViews();

    const trust = decideTrust(this.ports.trust);
    if (trust.kind === "trust-required") {
      // Registered rather than merely noted: `"limited"` means this extension is present in an
      // untrusted window and is expected to explain itself.
      this.ports.notify("warning", trust.message);
      this.trustSubscription ??= whenTrustGranted(this.ports.trust, () => {
        this.trustSubscription = null;
        this.start();
      });
      this.sessions_ = [];
      return this.settle({ kind: "trust-required", message: trust.message });
    }

    const folders = resolveWorkspaceRoots(this.ports.folders, this.ports.realpath);
    for (const folder of folders) {
      if (folder.problem !== null) {
        this.ports.notify(folder.usable ? "warning" : "error", folder.problem);
      }
    }

    // Deduplicated by *resolved* root, which is the workspace's identity everywhere else in this
    // client. Two folders can resolve to one directory -- the same folder added twice, or two
    // symlinks to it -- and two sessions for one root would mean two service processes holding the
    // same lock-bearing tree, and two tree nodes with the same id, which the editor rejects.
    const usable: ResolvedFolder[] = [];
    for (const folder of folders.filter((each) => each.usable)) {
      if (usable.some((kept) => kept.root === folder.root)) {
        this.ports.notify(
          "info",
          `${folder.folderPath} resolves to ${folder.root}, which this window already holds; ` +
            "it is shown once.",
        );
        continue;
      }
      usable.push(folder);
    }
    if (usable.length === 0) {
      this.sessions_ = [];
      return this.settle({ kind: "no-workspace", message: NO_WORKSPACE_MESSAGE });
    }

    // The first point at which this window is known to be one that could use a service. Resolution
    // -- and the error a machine with no executable earns -- happens here and in no other window.
    this.services_ ??= this.ports.services();
    const services = this.services_;
    this.sessions_ = usable.map((folder) => new WorkspaceSession(folder, services));
    this.views = this.ports.registerViews(this.sessions_);
    return this.settle({ kind: "ready", sessions: this.sessions_ });
  }

  /** Record the state this start arrived at, and say so -- on every path, including a re-start. */
  private settle(state: WorkbenchState): WorkbenchState {
    this.state_ = state;
    this.ports.announce(state);
    return state;
  }

  /**
   * Tear the window's Workbench down: views, the trust subscription, and every service process.
   *
   * Idempotent, because `deactivate()` and an explicit disposal both reach it, and a service killed
   * twice is a confusing log while a service killed never is an orphan.
   */
  async dispose(): Promise<void> {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.unregisterViews();
    this.trustSubscription?.dispose();
    this.trustSubscription = null;
    this.sessions_ = [];
    this.state_ = { kind: "inactive" };
    // Only what was built: a window that never reached `ready` has no provider, and asking a
    // factory for one in order to dispose it would resolve an executable at teardown time.
    const services = this.services_;
    this.services_ = null;
    await services?.dispose();
  }

  /** Drop the current view registration, if there is one. */
  private unregisterViews(): void {
    this.views?.dispose();
    this.views = null;
  }
}

/**
 * A provider for a machine where no service executable could be found.
 *
 * Row 4 of the plan's state table is Task 2's message; what activation owes is that the message
 * reaches a view instead of becoming a rejected promise nobody catches. Throwing on
 * {@link ServiceProvider.forWorkspace} puts it exactly where `views/model.ts`'s `askMethod` already
 * turns a throw into a `failed` outcome, which each view's `decideState` reads as
 * `service-unavailable`.
 */
export function unavailableServices(message: string): ServiceProvider {
  return {
    forWorkspace(): WorkspaceService {
      throw new Error(message);
    },
    async closeWorkspace(): Promise<void> {},
    async dispose(): Promise<void> {},
  };
}
