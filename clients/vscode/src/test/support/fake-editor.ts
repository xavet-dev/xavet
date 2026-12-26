/**
 * A small editor that is not one: enough of `vscode` to activate the real `extension.ts` in Node.
 *
 * `vscode` has no runtime outside an editor, so `extension.ts` -- the one shipped module that
 * imports it -- used to run only inside a VS Code window. {@link FakeEditor} loads the **compiled,
 * unchanged** extension through the manifest's own `main` and answers its one import. Everything
 * else the extension does is real: the resolver, the process manager, the views, the documents.
 *
 * It holds the members of the API that `extension.ts` uses and **throws for any other**, so an
 * extension that starts to use more of it fails here by name instead of reading an `undefined`.
 *
 * **It records and relays; it decides nothing.** What was registered can be asked for, an event is
 * fired when a test fires it, and a setting is reported exactly where a test wrote it. In
 * particular it reports a *workspace* value of a machine-scoped setting, which the pinned VS Code
 * does not: the extension is judged against the editor that filters least.
 *
 * **Taken on trust from VS Code**, and shown only by the Extension Host suite or by a person's look:
 *
 * * that `"scope": "machine"`, `enablement`, `when` and the other manifest clauses are enforced;
 * * that the trust prompt appears, and that `isTrusted` and the grant event follow it;
 * * that the window asks a provider for its nodes and draws them, opens a document on a click, and
 *   asks again after a change event (a test sees the event, not what the window makes of it);
 * * that `activationEvents` starts the extension and that closing a window ends it;
 * * the form `Uri.toString()` gives a URI. {@link FakeUri} repeats the one that was measured in a
 *   real host (`views/artifactUri.ts`); it is a copy and not evidence.
 */

import Module = require("node:module");
import * as path from "node:path";

import type { WorkbenchApi } from "../../extension";
import { ViewNode } from "../../views/model";
import { packageManifest } from "./extension-host";
import { Notice } from "./notice-recorder";
import { packageRoot } from "./package-tree";

/** Anything the extension or the editor gives back when it is done with something. */
interface Disposable {
  dispose(): unknown;
}

/** What the compiled entry point exports. */
interface ExtensionModule {
  activate(context: { subscriptions: Disposable[] }): WorkbenchApi;
  deactivate(): PromiseLike<void> | undefined;
}

/** `object`, except that reading a member it does not hold throws and names the member. */
function strict<T extends object>(name: string, object: T): T {
  return new Proxy(object, {
    get(target, member, receiver): unknown {
      if (typeof member === "string" && !(member in target)) {
        throw new Error(`extension.ts uses ${name}.${member}, which the fake editor does not hold`);
      }
      return Reflect.get(target, member, receiver);
    },
  });
}

/** `vscode.EventEmitter`: listeners in, one value out to each. */
class FakeEventEmitter<T> {
  private readonly listeners = new Set<(value: T) => unknown>();

  readonly event = (listener: (value: T) => unknown): Disposable => {
    this.listeners.add(listener);
    return { dispose: () => this.listeners.delete(listener) };
  };

  fire(value: T): void {
    for (const listener of [...this.listeners]) {
      listener(value);
    }
  }

  dispose(): void {
    this.listeners.clear();
  }
}

/** `encodeURIComponent`, plus the five characters it leaves alone and VS Code does not. */
function encoded(text: string): string {
  return encodeURIComponent(text).replace(
    /[!'()*]/g,
    (character) => `%${character.charCodeAt(0).toString(16).toUpperCase()}`,
  );
}

/**
 * As much of `vscode.Uri` as an artifact URI and a folder need: `scheme:/path?query`.
 *
 * `parse` decodes and `toString` encodes everything again, separators of the query included, so
 * `?root=/srv/x` comes back as `?root%3D%2Fsrv%2Fx`.
 */
export class FakeUri {
  private constructor(
    readonly scheme: string,
    readonly path: string,
    readonly query: string,
  ) {}

  static parse(text: string): FakeUri {
    const parts = /^([^:/?#]+):([^?#]*)(?:\?([^#]*))?$/.exec(text);
    if (parts === null) {
      throw new Error(`the fake editor reads scheme:/path?query, not ${text}`);
    }
    return new FakeUri(
      parts[1] as string,
      decodeURIComponent(parts[2] ?? ""),
      decodeURIComponent(parts[3] ?? ""),
    );
  }

  static file(fsPath: string): FakeUri {
    return new FakeUri("file", fsPath, "");
  }

  get fsPath(): string {
    return this.path;
  }

  toString(): string {
    const query = this.query === "" ? "" : `?${encoded(this.query)}`;
    return `${this.scheme}:${this.path.split("/").map(encoded).join("/")}${query}`;
  }
}

/** One row of a tree, as the extension described it to the editor. */
export class FakeTreeItem {
  id?: string;
  description?: string;
  tooltip?: string;
  contextValue?: string;
  command?: { command: string; title: string; arguments: unknown[] };

  constructor(
    readonly label: string,
    readonly collapsibleState: number,
  ) {}
}

/** The provider `extension.ts` registers for a view, as the editor would call it. */
interface TreeProvider {
  onDidChangeTreeData(listener: () => void): Disposable;
  getChildren(node?: ViewNode): Promise<ViewNode[]>;
  getTreeItem(node: ViewNode): FakeTreeItem;
}

/** The provider `extension.ts` registers for the artifact documents. */
interface DocumentProvider {
  onDidChange(listener: (uri: FakeUri) => void): Disposable;
  provideTextDocumentContent(uri: FakeUri): string;
}

/** Settings by their full name (`xavet.servicePath`), at one scope. */
type Settings = Readonly<Record<string, string>>;

/** What a window is opened with. */
export interface FakeWindow {
  /** The opened folders, as paths; not resolved for the caller, just as an editor does not. */
  readonly folders: readonly string[];
  readonly trusted: boolean;
  readonly userSettings?: Settings;
  /** The workspace's own `.vscode/settings.json`, reported although VS Code would filter it. */
  readonly workspaceSettings?: Settings;
  /** What a folder of a multi-root window sets, which only a read for that folder reports. */
  readonly folderSettings?: Settings;
}

/** Add to `map`, refuse a second owner, and remove again on disposal. */
function register<T>(map: Map<string, T>, what: string, id: string, value: T): Disposable {
  if (map.has(id)) {
    throw new Error(`${what} ${id} is already registered`);
  }
  map.set(id, value);
  return { dispose: () => map.delete(id) };
}

/** One window with the real extension activated in it. */
export class FakeEditor {
  readonly commands = new Map<string, () => Promise<unknown>>();
  readonly views = new Map<string, TreeProvider>();
  readonly documents = new Map<string, DocumentProvider>();
  readonly contextKeys = new Map<string, unknown>();
  /** Every line of the output channel. */
  readonly output: string[] = [];
  /** Every notification, in the order it popped up. */
  readonly popups: Notice[] = [];
  /** Every setting the extension asked about, by full name. */
  readonly settingsRead: string[] = [];
  /** How many view providers were ever registered: a rebuilt window registers its views again. */
  viewRegistrations = 0;

  /** What `activate()` returned. */
  readonly api: WorkbenchApi;

  private trusted: boolean;
  private folders: readonly string[];
  private userSettings: Settings;
  private workspaceSettings: Settings;
  private readonly folderSettings: Settings;
  private readonly subscriptions: Disposable[] = [];
  private readonly extension: ExtensionModule;
  private readonly trustGranted = new FakeEventEmitter<void>();
  private readonly foldersChanged = new FakeEventEmitter<unknown>();
  private readonly configurationChanged = new FakeEventEmitter<{
    affectsConfiguration(section: string): boolean;
  }>();

  constructor(window: FakeWindow) {
    this.trusted = window.trusted;
    this.userSettings = window.userSettings ?? {};
    this.workspaceSettings = window.workspaceSettings ?? {};
    this.folderSettings = window.folderSettings ?? {};
    this.folders = window.folders;
    this.extension = loadExtension(this.vscode());
    this.api = this.extension.activate({ subscriptions: this.subscriptions });
  }

  /** Trust is granted, as the editor reports it after the prompt. */
  grantTrust(): void {
    this.trusted = true;
    this.trustGranted.fire();
  }

  /** Folders are added to or removed from the window. */
  changeFolders(folders: readonly string[]): void {
    this.folders = folders;
    this.foldersChanged.fire(undefined);
  }

  /** The user edits their own settings. */
  changeUserSettings(settings: Settings): void {
    const changed = { ...this.userSettings, ...settings };
    this.userSettings = settings;
    this.reportChange(Object.keys(changed));
  }

  /** The workspace's `.vscode/settings.json` is rewritten. */
  changeWorkspaceSettings(settings: Settings): void {
    const changed = { ...this.workspaceSettings, ...settings };
    this.workspaceSettings = settings;
    this.reportChange(Object.keys(changed));
  }

  /** What an editor that shows `viewId` asks for: the top-level nodes. */
  async show(viewId: string): Promise<ViewNode[]> {
    const provider = this.views.get(viewId);
    if (provider === undefined) {
      throw new Error(`no provider is registered for the view ${viewId}`);
    }
    return provider.getChildren();
  }

  /** What a closing window does: `deactivate()`, then every subscription. */
  async close(): Promise<void> {
    await this.extension.deactivate();
    for (const subscription of this.subscriptions.splice(0)) {
      subscription.dispose();
    }
  }

  /** `affectsConfiguration` says that a key changed and not at which scope, as VS Code's does. */
  private reportChange(names: readonly string[]): void {
    this.configurationChanged.fire({
      affectsConfiguration: (section) =>
        names.some((name) => name === section || name.startsWith(`${section}.`)),
    });
  }

  /** The module `extension.ts` gets for `import * as vscode from "vscode"`. */
  private vscode(): object {
    // Captured by name because the getters below have a `this` of their own.
    const isTrusted = (): boolean => this.trusted;
    const workspaceFolders = (): { uri: FakeUri }[] | undefined =>
      this.folders.length === 0
        ? undefined
        : this.folders.map((folder) => ({ uri: FakeUri.file(folder) }));
    const popUp = (level: Notice["level"]) => async (message: string): Promise<undefined> => {
      this.popups.push({ level, message });
      return undefined;
    };
    return strict("vscode", {
      // Read by the compiled `import *`, which then uses this object itself and not a copy of it.
      __esModule: true,
      EventEmitter: FakeEventEmitter,
      TreeItem: FakeTreeItem,
      TreeItemCollapsibleState: strict("vscode.TreeItemCollapsibleState", {
        None: 0,
        Collapsed: 1,
      }),
      Uri: FakeUri,
      commands: strict("vscode.commands", {
        registerCommand: (id: string, run: () => Promise<unknown>) =>
          register(this.commands, "the command", id, run),
        executeCommand: async (id: string, key: string, value: unknown): Promise<void> => {
          if (id !== "setContext") {
            throw new Error(`the fake editor has no built-in command ${id}`);
          }
          this.contextKeys.set(key, value);
        },
      }),
      window: strict("vscode.window", {
        createOutputChannel: () => ({
          appendLine: (line: string) => this.output.push(line),
          dispose: () => undefined,
        }),
        showWarningMessage: popUp("warning"),
        showErrorMessage: popUp("error"),
        registerTreeDataProvider: (id: string, provider: TreeProvider) => {
          this.viewRegistrations += 1;
          return register(this.views, "the view", id, provider);
        },
      }),
      workspace: strict("vscode.workspace", {
        get isTrusted(): boolean {
          return isTrusted();
        },
        get workspaceFolders(): { uri: FakeUri }[] | undefined {
          return workspaceFolders();
        },
        onDidGrantWorkspaceTrust: this.trustGranted.event,
        onDidChangeWorkspaceFolders: this.foldersChanged.event,
        onDidChangeConfiguration: this.configurationChanged.event,
        registerTextDocumentContentProvider: (scheme: string, provider: DocumentProvider) =>
          register(this.documents, "the scheme", scheme, provider),
        getConfiguration: (namespace: string, scope?: FakeUri) =>
          // `inspect` and no `get`: the effective value cannot tell a user's choice from a
          // workspace's, so an extension that asked for it would be refused here.
          strict("vscode.workspace.getConfiguration()", {
            inspect: (key: string) => {
              const name = `${namespace}.${key}`;
              this.settingsRead.push(name);
              return {
                key: name,
                defaultValue: "",
                globalValue: this.userSettings[name],
                workspaceValue: this.workspaceSettings[name],
                // Reported only for a resource, which is when VS Code fills it in.
                workspaceFolderValue: scope === undefined ? undefined : this.folderSettings[name],
              };
            },
          }),
      }),
    });
  }
}

/**
 * The compiled entry point, freshly loaded, with `vscode` answered by `fake`.
 *
 * Fresh, because `extension.ts` holds its window in module variables: two windows of one test run
 * must not share them, as two windows of an editor do not. The hook lives only while the file is
 * loaded, and it answers one name; `activation.test.ts` pins that no other shipped module asks.
 */
function loadExtension(fake: object): ExtensionModule {
  const entry = path.resolve(packageRoot(), packageManifest()["main"] as string);
  const loader = Module as unknown as {
    _load(request: string, parent: unknown, isMain: boolean): unknown;
  };
  const load = loader._load;
  delete require.cache[entry];
  loader._load = function (request, parent, isMain): unknown {
    return request === "vscode" ? fake : load.call(this, request, parent, isMain);
  };
  try {
    return require(entry) as ExtensionModule;
  } finally {
    loader._load = load;
    delete require.cache[entry];
  }
}
