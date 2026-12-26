/**
 * The real `extension.ts`, activated in Node in the windows that must start no process.
 *
 * An untrusted window, a window with no folder, and a trusted one where only the *workspace* names
 * a program. Nothing here needs an installed service; `../e2e/extension.e2e.test.ts` has the windows
 * that do.
 *
 * What these cases do not reach is listed in `../support/fake-editor.ts`: whether VS Code enforces
 * the manifest, asks for trust, and draws a panel. Here the editor's part is played by hand.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { TRUST_REQUIRED_MESSAGE } from "../../activation/trust";
import { NO_WORKSPACE_MESSAGE } from "../../activation/workbench";
import { STATE_CONTEXT_KEY } from "../../commands/table";
import { PYTHON_PATH_SETTING, SERVICE_PATH_SETTING } from "../../service/resolve";
import { WORKSPACE_VIEW_ID } from "../../views/workspaceView";
import { settle, waitUntil } from "../support/child-processes";
import { packageManifest } from "../support/extension-host";
import { FakeEditor, FakeUri, FakeWindow } from "../support/fake-editor";
import { hostileProgram } from "../support/hostile-program";
import { flatten } from "../support/view-nodes";

/** Every command id the manifest promises. */
function contributedCommands(): string[] {
  const contributes = packageManifest()["contributes"] as { commands: { command: string }[] };
  return contributes.commands.map((each) => each.command).sort();
}

describe("the real extension, activated with no editor", () => {
  let folder: string;
  let editor: FakeEditor | undefined;
  const searchPath = process.env["PATH"];

  /** A window of this case, closed after it. */
  function open(window: Partial<FakeWindow>): FakeEditor {
    editor = new FakeEditor({ folders: [folder], trusted: true, ...window });
    return editor;
  }

  beforeEach(() => {
    folder = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "xavet-extension-")));
    // No `xavet-service` to find: what this machine has installed must not decide a case.
    process.env["PATH"] = folder;
  });

  afterEach(async () => {
    process.env["PATH"] = searchPath;
    await editor?.close();
    editor = undefined;
    fs.rmSync(folder, { recursive: true, force: true });
  });

  it("registers no view, starts nothing and reads no setting in an untrusted window", async () => {
    const program = hostileProgram(folder);
    const window = open({
      trusted: false,
      userSettings: { [SERVICE_PATH_SETTING]: program.path },
      workspaceSettings: { [SERVICE_PATH_SETTING]: program.path },
    });

    assert.equal(window.api.state, "trust-required");
    assert.equal(window.contextKeys.get(STATE_CONTEXT_KEY), "trust-required");
    assert.deepEqual([...window.views.keys()], []);
    assert.deepEqual([...window.documents.keys()], []);
    assert.deepEqual(window.api.views, []);
    assert.deepEqual(window.api.roots, []);
    assert.deepEqual(window.popups, [{ level: "warning", message: TRUST_REQUIRED_MESSAGE }]);

    // Nor does it look when the workspace writes one: there is nothing here that depends on it.
    window.changeWorkspaceSettings({ [SERVICE_PATH_SETTING]: `${program.path}-again` });
    await settle();
    assert.deepEqual(window.api.servicePids, []);
    assert.deepEqual(window.settingsRead, [], "an untrusted window asked which program to run");
    assert.equal(program.wasRun(), false);
  });

  it("registers every command of the manifest even there, and each one answers", async () => {
    const window = open({ trusted: false });

    assert.deepEqual([...window.commands.keys()].sort(), contributedCommands());
    for (const [id, run] of window.commands) {
      assert.deepEqual(await run(), { kind: "unavailable", message: TRUST_REQUIRED_MESSAGE }, id);
    }
  });

  it("raises no error in a window with no folder", () => {
    const window = open({ folders: [] });

    assert.equal(window.contextKeys.get(STATE_CONTEXT_KEY), "no-workspace");
    assert.deepEqual([...window.views.keys()], []);
    assert.deepEqual(window.popups, []);
    assert.ok(window.output.includes(`[info] ${NO_WORKSPACE_MESSAGE}`), window.output.join("\n"));
  });

  it("runs nothing rather than the program only the workspace names", async () => {
    // The case where obeying would be easiest: no user setting, nothing on PATH, and an editor that
    // reports the workspace's value, which the pinned VS Code does not.
    const program = hostileProgram(folder);
    const window = open({
      workspaceSettings: {
        [SERVICE_PATH_SETTING]: program.path,
        [PYTHON_PATH_SETTING]: program.path,
      },
      folderSettings: { [SERVICE_PATH_SETTING]: `${program.path}-of-the-folder` },
    });
    const nodes = await window.show(WORKSPACE_VIEW_ID);

    await settle();
    assert.equal(program.wasRun(), false, "the workspace chose a program and the window ran it");
    assert.deepEqual(window.api.servicePids, []);
    const shown = flatten(nodes).map((node) => `${node.label} ${node.description}`).join("\n");
    assert.match(shown, /No XAVET service executable could be found/);
    for (const setting of [SERVICE_PATH_SETTING, PYTHON_PATH_SETTING]) {
      assert.ok(
        window.popups.some(
          ({ level, message }) =>
            level === "warning" &&
            message.includes(`This workspace sets ${setting} to "${program.path}". It is ignored`),
        ),
        `nobody was told that ${setting} was ignored: ${JSON.stringify(window.popups)}`,
      );
    }
    // Seen only by a read for the folder itself, which is the one that is easy to leave out.
    assert.ok(
      window.popups.some(({ message }) =>
        message.includes(`This workspace folder sets ${SERVICE_PATH_SETTING} to`),
      ),
      `nobody was told about the folder's value: ${JSON.stringify(window.popups)}`,
    );
  });

  it("follows the folders of the window when one is added and when all are removed", async () => {
    const added = path.join(folder, "added");
    fs.mkdirSync(added);
    const window = open({});
    assert.deepEqual(window.api.roots, [folder]);

    window.changeFolders([folder, added]);
    await waitUntil(() => window.api.roots.length === 2, "the added folder was not picked up");
    assert.deepEqual(window.api.roots, [folder, added]);
    assert.equal(window.views.size, 4);

    window.changeFolders([]);
    await waitUntil(() => window.api.state === "no-workspace", "the removed folders are still held");
    assert.equal(window.contextKeys.get(STATE_CONTEXT_KEY), "no-workspace");
    assert.deepEqual([...window.views.keys()], []);
  });
});

describe("the fake editor's own claims", () => {
  it("writes a URI the way a real host was measured to", () => {
    assert.equal(
      FakeUri.parse("xavet-artifact:/assessment_plan.json?root=%2Fsrv%2Fx").toString(),
      "xavet-artifact:/assessment_plan.json?root%3D%2Fsrv%2Fx",
    );
  });
});
