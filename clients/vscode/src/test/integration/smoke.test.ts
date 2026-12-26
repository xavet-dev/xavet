/**
 * The Extension Host smoke test (M2Db-2, Task 10).
 *
 * `harness.test.ts` proves the harness runs. This file proves the **extension** runs: in a real VS
 * Code Desktop window, over a real assessment workspace built by the real CLI, answered by the real
 * `xavet-service` process the extension resolved and spawned for itself. Nothing here is a fixture
 * response -- the unit tier already owns that question, and answers it far faster.
 *
 * **Two phases, two windows, and the second one is the interesting one.**
 * `@vscode/test-electron` appends `--disable-workspace-trust` to its own fixed argument list
 * *after* whatever `launchArgs` it was handed (`out/runTest.js`), so a launch argument cannot
 * displace it and every workspace in a `runTests()` window is trusted. A trust test run in that
 * window would pass for the wrong reason -- forever, and silently. So `runTest.ts` launches a
 * **second** editor with its own profile and without that flag, and `XAVET_SMOKE_PHASE` tells this
 * file which window it is in. The untrusted phase's first assertion is
 * `vscode.workspace.isTrusted === false`: if the arrangement is ever lost, the suite fails rather
 * than becoming vacuous.
 *
 * **What each phase may assert about is different, so the two describes are mutually exclusive.**
 * Mocha runs whichever one the phase selected and the other is not declared at all -- a pending
 * test is indistinguishable from a passing one at a glance, and this is the one file where that
 * confusion would hide a whole missing window.
 *
 * **The extension's own API is what makes registration observable.** VS Code offers no way to ask
 * which `TreeDataProvider`s are registered, which workspaces a window resolved, or which service
 * processes it owns; `activate()` returning a small read-only {@link WorkbenchApi} does, and it is
 * the ordinary way a VS Code extension exposes anything at all. Everything in it is a projection of
 * state `activation/workbench.ts` already holds.
 *
 * **What the extension does is also asked with no window at all**, over a fake editor, and those
 * suites are the ordinary checks: `../e2e/extension.e2e.test.ts` with the real service, and
 * `../unit/extension.test.ts` for the windows that must start nothing. What only this file can show
 * is the editor's own half: that VS Code starts the extension and accepts every registration, that
 * a trusted and an untrusted window are what it says they are, that a real `Uri` survives the way to
 * an artifact document, and that a machine-scoped value written by a workspace is withheld.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import { COMMANDS } from "../../commands/table";
import type { WorkbenchApi } from "../../extension";
import { findOnPath } from "../../service/pathLookup";
import {
  PYTHON_PATH_SETTING,
  SERVICE_PATH_SETTING,
  resolveServiceCommand,
} from "../../service/resolve";
import { ARTIFACT_URI_SCHEME, parseArtifactUri } from "../../views/artifactUri";
import { INTAKE_VIEW_ID } from "../../views/intakeView";
import { ViewNode } from "../../views/model";
import { PLAN_VIEW_ID } from "../../views/planView";
import { SCOPE_VIEW_ID } from "../../views/scopeView";
import { WORKSPACE_VIEW_ID } from "../../views/workspaceView";
import { alive, waitUntilGone } from "../support/child-processes";
import { packageManifest } from "../support/extension-host";
import { inspectSetting } from "../support/host-configuration";
import {
  IGNORED_WORKSPACE_SERVICE_PATH,
  SMOKE_WORKSPACE_VARIABLE,
  SmokePhase,
  WORKSPACE_SETTING_CONTROL,
  WORKSPACE_SETTING_CONTROL_VALUE,
  seedWorkspaceSettings,
  smokePhase,
  smokeServicePath,
  smokeWorkspaceRoot,
} from "../support/fixture-workspace";
import { flatten, named } from "../support/view-nodes";

/** The four views this plan contributes, in the order the manifest declares them. */
const VIEW_IDS: readonly string[] = [WORKSPACE_VIEW_ID, INTAKE_VIEW_ID, SCOPE_VIEW_ID, PLAN_VIEW_ID];

/**
 * A real service does real work: spawning one and reading four views over it is not instant.
 *
 * The plan the views read was built by the launcher before the editor started
 * (`support/fixture-workspace.ts`), so what this budget covers is the window's own work -- an
 * activation, one child process per folder, and the reads each view makes.
 */
const SMOKE_TIMEOUT_MS = 180_000;

/** Which window this is, and the workspace the launcher opened in it. */
const PHASE: SmokePhase = smokePhase();
const FIXTURE_ROOT = smokeWorkspaceRoot();

/** This package's identity, as VS Code knows it. */
function extensionId(): string {
  const manifest = packageManifest() as { publisher: string; name: string };
  return `${manifest.publisher}.${manifest.name}`;
}

/** The extension under development, activated, with the API it exports. */
async function activated(): Promise<{ extension: vscode.Extension<WorkbenchApi>; api: WorkbenchApi }> {
  const extension = vscode.extensions.getExtension<WorkbenchApi>(extensionId());
  assert.ok(extension !== undefined, `the extension under development is not loaded: ${extensionId()}`);
  const api = await extension.activate();
  assert.equal(extension.isActive, true, "the extension did not activate");
  assert.ok(api !== undefined, "activate() returned nothing for the Extension Host suite to observe");
  return { extension, api };
}

/** The folders this window opened, as the editor reports them. */
function openedFolders(): string[] {
  return (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri.fsPath);
}

if (PHASE === "trusted") {
  describe("the Assessor Workbench in a trusted assessment workspace", function () {
    this.timeout(SMOKE_TIMEOUT_MS);

    let api: WorkbenchApi;

    before(async function () {
      // The non-vacuity anchor for this phase, stated before anything is read: every assertion
      // below is about a *trusted* window, and a window that turned out to be untrusted would
      // register nothing and pass every "no view" check for the wrong reason.
      assert.equal(vscode.workspace.isTrusted, true, "this phase must run in a trusted window");
      assert.ok(FIXTURE_ROOT.length > 0, `${SMOKE_WORKSPACE_VARIABLE} names no fixture workspace`);
      assert.deepEqual(openedFolders(), [FIXTURE_ROOT], "the launcher did not open the fixture");
      ({ api } = await activated());
    });

    it("activates and registers every contributed command and all four views", async function () {
      assert.equal(api.state, "ready");

      const registered = await vscode.commands.getCommands(true);
      for (const command of COMMANDS) {
        assert.ok(registered.includes(command.id), `${command.id} has no registered handler`);
      }

      // The registrar's own record, and the manifest's declaration, asserted against each other:
      // a view contributed with no provider shows an empty panel and a provider for an
      // uncontributed id shows nothing at all, and neither one is visible from the other side.
      assert.deepEqual([...api.views].sort(), [...VIEW_IDS].sort());
      const contributed = ((packageManifest()["contributes"] as Record<string, unknown>)["views"] as
        Record<string, readonly { id: string }[]>)["xavet"];
      assert.ok(contributed !== undefined);
      assert.deepEqual(contributed.map((view) => view.id).sort(), [...VIEW_IDS].sort());
    });

    it("populates the workspace view from the real spawned service, on a resolved absolute root", async function () {
      // Protocol §3.2's client obligation, observed on the value that actually went on the wire.
      assert.deepEqual(api.roots, [FIXTURE_ROOT]);
      const root = api.roots[0] as string;
      assert.ok(path.isAbsolute(root), `${root} is not absolute`);
      assert.equal(root, fs.realpathSync.native(root), `${root} is not already resolved`);

      // Nothing has been asked for yet, so nothing has been spawned yet -- the laziness Task 4
      // asserts over ports, observed here on the shipped extension.
      assert.deepEqual(api.servicePids, [], "a service was spawned before any view asked for one");

      const nodes = await api.nodes(WORKSPACE_VIEW_ID);
      assert.ok(nodes.length > 0, "the workspace view produced no nodes");
      assert.equal(api.servicePids.length, 1, "exactly one service process serves one workspace");

      // The service answered, and the answer is the fixture's: `workspace.show`'s own `root` key,
      // read from under that method's own group rather than from anywhere in the tree.
      const shown = named(named(nodes, "workspace.show").children, "root");
      assert.equal(shown.description, root, "workspace.show did not describe the fixture");

      // A workspace built by the CLI four verbs ago is a workspace the service can open: the
      // headline is a state about *this* folder rather than a service that could not be reached.
      const headline = nodes[0] as ViewNode;
      assert.equal(headline.kind, "notice");
      assert.ok(
        ["Valid", "Validation issues", "Locked"].includes(headline.label),
        `the fixture workspace was not opened: ${headline.label} -- ${headline.description}`,
      );
    });

    it("opens an artifact document showing content the service rendered", async function () {
      const planNodes = await api.nodes(PLAN_VIEW_ID);
      const openable = flatten(planNodes).filter((node) => node.open !== undefined);
      assert.ok(openable.length > 0, "the plan view offered no artifact to open");

      const first = openable[0] as ViewNode;
      const identity = parseArtifactUri(first.open as string);
      assert.ok(identity !== null, `${String(first.open)} is not an artifact URI`);
      assert.equal(identity.root, FIXTURE_ROOT);

      const uri = vscode.Uri.parse(first.open as string);
      assert.equal(uri.scheme, ARTIFACT_URI_SCHEME);
      const document = await vscode.workspace.openTextDocument(uri);
      assert.equal(document.uri.scheme, ARTIFACT_URI_SCHEME);

      const rendered: unknown = JSON.parse(document.getText());
      assert.ok(
        typeof rendered === "object" && rendered !== null && !Array.isArray(rendered),
        "an artifact document is a JSON object",
      );

      // The document shows what the *tree beside it* shows, key for key. That rules out all four
      // "cannot be shown" documents in one assertion -- each of them is a small object with its own
      // fixed keys -- and it does it by comparing the service's own content with itself rather than
      // against anything written here.
      const contentKeys = named(first.children, "content").children.map((child) => child.label);
      assert.ok(contentKeys.length > 0, `the plan view shows no content for ${identity.name}`);
      assert.deepEqual(
        Object.keys(rendered as Record<string, unknown>).sort(),
        [...contentKeys].sort(),
        `the artifact ${identity.name} was not rendered: ${document.getText().slice(0, 400)}`,
      );
    });

    it("never lets the workspace's own settings.json choose the executable", function () {
      // The fixture carries a `.vscode/settings.json` naming an executable, which is what an
      // assessment workspace -- SUT-derived content -- is assumed to be able to do. Three separate
      // things have to be true for that to be harmless, and only a real editor can show the first.
      const settingsFile = path.join(FIXTURE_ROOT, ".vscode", "settings.json");
      assert.ok(fs.existsSync(settingsFile), `the fixture carries no ${settingsFile} to ignore`);
      assert.ok(
        fs.readFileSync(settingsFile, "utf8").includes(IGNORED_WORKSPACE_SERVICE_PATH),
        "the fixture's workspace settings do not name an executable, so this case judges nothing",
      );

      const inspected = vscode.workspace.getConfiguration("xavet").inspect<string>("servicePath");
      assert.ok(inspected !== undefined, "the setting this extension contributes is not registered");

      // 1. The editor itself does not apply it: `"scope": "machine"` is enforced, so the effective
      //    value is still the user's. Which value that is depends on the route the launcher took --
      //    the service it found, or the default where it seeded none -- so the launcher says it.
      const seeded = smokeServicePath();
      assert.notEqual(
        seeded,
        IGNORED_WORKSPACE_SERVICE_PATH,
        "the user and the workspace name the same executable, so this case judges nothing",
      );
      assert.equal(
        inspected.globalValue ?? "",
        seeded,
        "the user-level value is not the one the launcher seeded into this profile",
      );
      assert.equal(
        vscode.workspace.getConfiguration("xavet").get<string>("servicePath"),
        seeded,
        "the editor applied a machine-scoped setting written by the workspace",
      );

      // 2. **Measured on the pinned host, and this is the only place it can be measured.** The
      //    value does not reach the extension host at all: `inspect().workspaceValue` reads the
      //    workspace `ConfigurationModel` that was *serialized to this process*, and that model is
      //    rebuilt without its raw contents -- so its `rawConfiguration` is itself, already filtered
      //    of MACHINE-scoped keys. A reading of the window-process source says the opposite (there
      //    the raw JSON is retained and `inspect()` re-reads it), which is exactly why this is
      //    asserted against the editor rather than argued from the code. `resolve.ts`'s
      //    ignored-value notice is therefore unreachable *for this scope on this version*; it is
      //    kept because it costs one branch, because the unit tier proves it says the right thing,
      //    and because the day a host does report the attempt is the day the user should hear about
      //    it rather than the day someone notices the branch was deleted.
      assert.equal(
        inspected.workspaceValue,
        undefined,
        "this host now reports a machine-scoped workspace value: the ignored-value notice has " +
          "become reachable, and `docs/assessor-workbench-extension.md` says it is not",
      );

      // 2a. The control, without which 2 above is satisfied by a settings file that was never read
      //     at all. `files.eol` is seeded into the same file and is an ordinary resource-scoped
      //     key, so the editor applies it and reports it -- which is what makes "the machine-scoped
      //     key is missing" a statement about the *filter* rather than about the file.
      assert.equal(
        vscode.workspace.getConfiguration().inspect<string>(WORKSPACE_SETTING_CONTROL)
          ?.workspaceValue,
        WORKSPACE_SETTING_CONTROL_VALUE,
        `the fixture's ${WORKSPACE_SETTING_CONTROL} did not reach the extension host either, so ` +
          "the assertion above says only that this window never read the file",
      );

      // 2b. And the **folder**-scoped read, which the resolver makes and which had been argued from
      //     the source rather than measured. `workspaceFolderValue` is populated only for a
      //     configuration obtained *for a resource*, so this is the only read that could ever show
      //     one. Its limit is worth stating rather than glossing: this phase opens a **single**
      //     folder, and VS Code gives a single-folder window no folder scope distinct from its
      //     workspace scope. So this pins the shipped read path answering nothing, not the MACHINE
      //     filter a multi-root window would exercise.
      const folder = (vscode.workspace.workspaceFolders ?? [])[0];
      assert.ok(folder !== undefined, "the window holds no folder to inspect for");
      const scoped = vscode.workspace
        .getConfiguration("xavet", folder.uri)
        .inspect<string>("servicePath");
      assert.ok(scoped !== undefined, "the setting this extension contributes is not registered");
      assert.equal(
        scoped.workspaceFolderValue,
        undefined,
        "this host now reports a machine-scoped folder value: the ignored-value notice has " +
          "become reachable, and `docs/assessor-workbench-extension.md` says it is not",
      );
      assert.equal(scoped.workspaceValue, undefined, "a scoped read saw what the unscoped one did not");

      // 3. Whatever the editor reports, the resolver's answer is not the workspace's -- and the
      //    window really is running on it. This is the property the other two only support.
      const resolution = resolveServiceCommand({
        configuration: inspectSetting,
        lookUpOnPath: findOnPath,
      });
      assert.ok(resolution.kind === "resolved", JSON.stringify(resolution));
      assert.notEqual(
        resolution.command.command,
        IGNORED_WORKSPACE_SERVICE_PATH,
        "the workspace chose the executable this window runs",
      );
      if (seeded !== "") {
        assert.equal(resolution.command.command, seeded, "the user's own choice was not obeyed");
      }
      assert.equal(api.state, "ready");
      assert.ok(api.servicePids.length > 0, "the window has no service to have refused anything for");
    });

    it("does not restart its services when the workspace rewrites the value it ignores", async function () {
      // `affectsConfiguration` is scope-blind, so this event fires for a workspace-scoped value
      // exactly as it does for a user-level one -- and the extension used to rebuild on it
      // unconditionally: every service child killed and re-spawned, every in-flight read failed and
      // every open artifact document stale, on a change that provably resolves to the same command.
      // SUT-derived content writing `.vscode/settings.json` could drive that in a loop.
      const before = [...api.servicePids];
      assert.ok(before.length > 0, "nothing had been spawned, so a restart would be invisible");

      const changed = new Promise<void>((resolve, reject) => {
        const timer = setTimeout(() => {
          subscription.dispose();
          reject(new Error("the editor never reported the workspace settings file changing"));
        }, 60_000);
        const subscription = vscode.workspace.onDidChangeConfiguration((event) => {
          if (!event.affectsConfiguration(SERVICE_PATH_SETTING)) {
            return;
          }
          clearTimeout(timer);
          subscription.dispose();
          resolve();
        });
      });
      // A *different* ignored value, so the file really changed and the editor really re-read it.
      seedWorkspaceSettings(FIXTURE_ROOT, {
        [SERVICE_PATH_SETTING]: `${IGNORED_WORKSPACE_SERVICE_PATH}-again`,
        [PYTHON_PATH_SETTING]: "/nonexistent/python-chosen-by-the-workspace",
      });
      await changed;

      // The extension's listener was registered before this one, so its decision has already been
      // made; the wait is for the teardown it would have started -- which disposes every child and
      // replaces the pool -- to become observable.
      await new Promise<void>((resolve) => setTimeout(resolve, 3_000));

      assert.deepEqual(
        [...api.servicePids],
        before,
        "the window tore its services down over a workspace value it does not read",
      );
      assert.deepEqual([...api.views].sort(), [...VIEW_IDS].sort());
      assert.equal(api.state, "ready");
    });

    // Declared last on purpose: it takes the window's services away, and everything above needs
    // them. Mocha runs the cases of a file in declaration order.
    it("disposes every service process when the window goes away", async function () {
      const pids = [...api.servicePids];
      assert.ok(pids.length > 0, "nothing was spawned, so nothing would prove disposal");
      for (const pid of pids) {
        assert.ok(alive(pid), `the service process ${String(pid)} was already gone`);
      }

      // `deactivate()` is exactly what VS Code calls when the window closes, and it is what
      // `shutdown()` runs -- the same teardown, reachable from a test that has to survive it.
      await api.shutdown();

      assert.equal(api.state, "inactive");
      assert.deepEqual(api.servicePids, []);
      for (const pid of pids) {
        await waitUntilGone(pid);
      }
    });
  });
}

if (PHASE === "untrusted") {
  describe("the Assessor Workbench in an untrusted workspace", function () {
    this.timeout(SMOKE_TIMEOUT_MS);

    let api: WorkbenchApi;
    let extension: vscode.Extension<WorkbenchApi>;

    before(async function () {
      // The non-vacuity anchor. `@vscode/test-electron` makes every workspace trusted, so this
      // phase runs in a second editor launched without `--disable-workspace-trust`; if that ever
      // regresses, this line fails instead of the whole describe passing for the wrong reason.
      assert.equal(
        vscode.workspace.isTrusted,
        false,
        "this window is trusted, so nothing below would be evidence about an untrusted one",
      );
      assert.ok(FIXTURE_ROOT.length > 0, `${SMOKE_WORKSPACE_VARIABLE} names no fixture workspace`);
      // A real folder, not an empty window: "registers nothing" is only a claim when there was
      // something it could have registered for.
      assert.deepEqual(openedFolders(), [FIXTURE_ROOT]);
      ({ extension, api } = await activated());
    });

    it("activates, and says so, rather than being disabled", function () {
      assert.equal(extension.isActive, true);
      const capabilities = packageManifest()["capabilities"] as Record<string, { supported: unknown }>;
      assert.equal(
        capabilities["untrustedWorkspaces"]?.supported,
        "limited",
        "`false` would disable the extension, and a disabled extension cannot report anything",
      );
      assert.equal(api.state, "trust-required");
    });

    it("registers no view and spawns no process", function () {
      assert.deepEqual(api.views, [], "an untrusted window registered a view");
      assert.deepEqual(api.roots, [], "an untrusted window resolved a workspace to read");
      assert.deepEqual(api.servicePids, [], "an untrusted window spawned a service process");
    });

    it("still registers every contributed command, so no manifest id is a broken promise", async function () {
      const registered = await vscode.commands.getCommands(true);
      for (const command of COMMANDS) {
        assert.ok(registered.includes(command.id), `${command.id} has no registered handler`);
      }
    });
  });
}
