/**
 * The real `extension.ts`, activated in Node, over the real service and a real workspace.
 *
 * The Extension Host suite asks the same questions inside a VS Code window (`../integration/`), and
 * a window opens over somebody's work. Here the compiled extension is unchanged, `xavet-service` is
 * the installed one, the workspace is built by the real CLI, and only the editor is a stand-in
 * (`../support/fake-editor.ts`). It goes one step further than the window can: it calls the
 * registered `TreeDataProvider` and document provider themselves, where a real host shows a test
 * only what `activate()` returned.
 *
 * What it does not reach, beside the fake editor's own list: that VS Code withholds the workspace's
 * value of a machine-scoped setting. Here it is *not* withheld, and the extension has to ignore it.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { STATE_CONTEXT_KEY } from "../../commands/table";
import { PYTHON_PATH_SETTING, SERVICE_PATH_SETTING } from "../../service/resolve";
import { ARTIFACT_URI_SCHEME } from "../../views/artifactUri";
import { INTAKE_VIEW_ID } from "../../views/intakeView";
import { PLAN_VIEW_ID } from "../../views/planView";
import { SCOPE_VIEW_ID } from "../../views/scopeView";
import { WORKSPACE_VIEW_ID } from "../../views/workspaceView";
import { alive, settle, waitUntil, waitUntilGone } from "../support/child-processes";
import { packageManifest } from "../support/extension-host";
import { FakeEditor, FakeUri, FakeWindow } from "../support/fake-editor";
import {
  ServiceConfiguration,
  applyEnvironment,
  buildFixtureWorkspace,
  resolveCliInvocation,
  resolveServiceConfiguration,
} from "../support/fixture-workspace";
import { HostileProgram, hostileProgram } from "../support/hostile-program";
import { flatten, named } from "../support/view-nodes";

/** A real service and a workspace built by the real CLI: none of it is instant. */
const SUITE_TIMEOUT_MS = 180_000;

const VIEW_IDS = [WORKSPACE_VIEW_ID, INTAKE_VIEW_ID, SCOPE_VIEW_ID, PLAN_VIEW_ID].sort();

describe("the real extension over the real service, with no editor", function () {
  this.timeout(SUITE_TIMEOUT_MS);

  let configuration: ServiceConfiguration;
  let restoreEnv: (() => void) | undefined;
  let root: string;
  let parent: string | undefined;
  let scratch: string;
  let program: HostileProgram;
  let editor: FakeEditor | undefined;

  before(function () {
    configuration = resolveServiceConfiguration();
    restoreEnv = applyEnvironment(configuration.env);
    ({ root, parent } = buildFixtureWorkspace(resolveCliInvocation()));
    scratch = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "xavet-extension-")));
    program = hostileProgram(scratch);
  });

  afterEach(async function () {
    await editor?.close();
    editor = undefined;
  });

  after(function () {
    restoreEnv?.();
    for (const directory of [parent, scratch]) {
      if (directory !== undefined) {
        fs.rmSync(directory, { recursive: true, force: true });
      }
    }
  });

  /** A trusted window on the fixture, set up as the launcher sets up a real one. */
  function open(window: Partial<FakeWindow> = {}): FakeEditor {
    editor = new FakeEditor({
      folders: [root],
      trusted: true,
      userSettings: configuration.settings,
      ...window,
    });
    return editor;
  }

  /** The workspace view as the service filled it, and the one process that did. */
  async function showWorkspace(window: FakeEditor): Promise<number> {
    const nodes = await window.show(WORKSPACE_VIEW_ID);
    const shown = named(named(nodes, "workspace.show").children, "root");
    assert.equal(shown.description, root, "workspace.show did not describe the fixture");
    assert.equal(window.api.servicePids.length, 1, "one service process serves one workspace");
    const pid = window.api.servicePids[0] as number;
    assert.ok(alive(pid), `the service process ${String(pid)} is not running`);
    return pid;
  }

  it("registers the commands and the views of the manifest, and starts nothing yet", async function () {
    const window = open();
    const contributes = packageManifest()["contributes"] as {
      commands: { command: string }[];
      views: Record<string, { id: string }[]>;
    };

    assert.equal(window.api.state, "ready");
    assert.equal(window.contextKeys.get(STATE_CONTEXT_KEY), "ready");
    assert.deepEqual(
      [...window.commands.keys()].sort(),
      contributes.commands.map((each) => each.command).sort(),
    );
    assert.deepEqual([...window.views.keys()].sort(), VIEW_IDS);
    assert.deepEqual((contributes.views["xavet"] ?? []).map((view) => view.id).sort(), VIEW_IDS);
    assert.deepEqual([...window.api.views].sort(), VIEW_IDS);
    assert.deepEqual([...window.documents.keys()], [ARTIFACT_URI_SCHEME]);
    await settle();
    assert.deepEqual(window.api.servicePids, [], "a service was started before a view asked");
  });

  it("fills the workspace view from the service, for a folder opened through a link", async function () {
    const link = path.join(scratch, "link-to-the-workspace");
    fs.symlinkSync(root, link);
    const window = open({ folders: [link] });

    assert.deepEqual(window.api.roots, [root], "the link itself would go on the wire");
    await showWorkspace(window);

    const [headline] = await window.show(WORKSPACE_VIEW_ID);
    assert.ok(headline !== undefined);
    assert.equal(headline.kind, "notice");
    assert.ok(
      ["Valid", "Validation issues", "Locked"].includes(headline.label),
      `the fixture workspace was not opened: ${headline.label} -- ${headline.description}`,
    );
  });

  it("opens an artifact of the plan as the document its row points at", async function () {
    const window = open();
    const openable = flatten(await window.show(PLAN_VIEW_ID)).filter((node) => node.open);
    const node = openable[0];
    assert.ok(node !== undefined, "the plan view offered no artifact to open");

    // The way of a click: the row's command, its URI, and whoever answers for that scheme.
    const item = window.views.get(PLAN_VIEW_ID)?.getTreeItem(node);
    assert.equal(item?.command?.command, "vscode.open");
    const uri = item.command.arguments[0] as FakeUri;
    const text = window.documents.get(uri.scheme)?.provideTextDocumentContent(uri);
    assert.ok(text !== undefined, `nobody answers for ${uri.scheme}`);

    // Key for key what the tree beside it shows, which no "cannot be shown" document is.
    const content = named(node.children, "content").children.map((child) => child.label);
    assert.ok(content.length > 0, `the plan view shows no content for ${node.label}`);
    assert.deepEqual(Object.keys(JSON.parse(text) as object).sort(), [...content].sort());
  });

  it("tells the editor to ask again for the rows and the open document on a refresh", async function () {
    const window = open();
    const [openable] = flatten(await window.show(PLAN_VIEW_ID)).filter((node) => node.open);
    assert.ok(openable !== undefined, "the plan view offered no artifact to open");

    const redrawn = new Set<string>();
    for (const [viewId, provider] of window.views) {
      provider.onDidChangeTreeData(() => redrawn.add(viewId));
    }
    const changed: string[] = [];
    window.documents.get(ARTIFACT_URI_SCHEME)?.onDidChange((uri) => changed.push(uri.toString()));

    await window.commands.get("xavet.refresh")?.();

    await waitUntil(() => redrawn.size === VIEW_IDS.length, "a refresh left a view as it was");
    const uri = FakeUri.parse(openable.open as string).toString();
    await waitUntil(() => changed.includes(uri), "a refresh left the open document as it was");
  });

  it("never runs the program the workspace names, though this editor reports it", async function () {
    const window = open({
      workspaceSettings: {
        [SERVICE_PATH_SETTING]: program.path,
        [PYTHON_PATH_SETTING]: program.path,
      },
    });

    await showWorkspace(window);
    assert.equal(program.wasRun(), false, "the workspace chose the program this window ran");
    for (const setting of [SERVICE_PATH_SETTING, PYTHON_PATH_SETTING]) {
      assert.ok(
        window.popups.some(({ message }) => message.includes(`This workspace sets ${setting} to`)),
        `nobody was told that ${setting} was ignored: ${JSON.stringify(window.popups)}`,
      );
    }
  });

  it("keeps its service when the workspace rewrites that value, and not when the user does", async function () {
    const window = open({ workspaceSettings: { [SERVICE_PATH_SETTING]: program.path } });
    const pid = await showWorkspace(window);

    const rewritten = `${program.path}-again`;
    window.changeWorkspaceSettings({ [SERVICE_PATH_SETTING]: rewritten });
    assert.ok(
      window.popups.some(({ message }) => message.includes(rewritten)),
      "the extension did not notice the change, so keeping the service says nothing",
    );
    assert.equal(await showWorkspace(window), pid, "a value nobody reads restarted the service");
    assert.equal(window.viewRegistrations, VIEW_IDS.length, "the window was rebuilt");

    // The control: the same event over a value that *is* read ends this service.
    window.changeUserSettings({ [SERVICE_PATH_SETTING]: path.join(scratch, "not-there") });
    await waitUntilGone(pid);
  });

  it("brings the views up when trust is granted, and starts nothing before", async function () {
    const window = open({ trusted: false });
    await settle();
    assert.deepEqual([...window.views.keys()], []);
    assert.deepEqual(window.api.servicePids, []);

    window.grantTrust();

    assert.equal(window.contextKeys.get(STATE_CONTEXT_KEY), "ready");
    assert.deepEqual([...window.views.keys()].sort(), VIEW_IDS);
    await showWorkspace(window);
  });

  it("ends every service and takes its views back when the window closes", async function () {
    const window = open();
    const pid = await showWorkspace(window);

    // `deactivate()` first, which is what VS Code waits for: the process is gone when it answers.
    await window.api.shutdown();
    assert.equal(alive(pid), false, "the window went away before its service did");

    await window.close();
    assert.equal(window.api.state, "inactive");
    assert.deepEqual(window.api.servicePids, []);
    assert.equal(window.contextKeys.get(STATE_CONTEXT_KEY), "inactive");
    assert.deepEqual([...window.views.keys()], []);
    assert.deepEqual([...window.documents.keys()], []);
    assert.deepEqual([...window.commands.keys()], []);
  });
});
