/**
 * The M2Db exit condition as an observable flow: a workspace opened, validated and inspected end to
 * end over a real spawned service, without one byte of the workspace being hand-edited.
 *
 * The other half of `../unit/m2dbAcceptance.test.ts`, whose header says how the milestone's
 * acceptance is divided. The flow composes the shipped modules itself: the real `resolve.ts`
 * decision, a real `ServiceProcessPool`, a real `WorkspaceSession`, the four real view providers and
 * the real `ArtifactDocumentProvider`. It owns its service, so every call goes through a recording
 * `ServiceProvider`, and "no mutating method is reached" is an observation of what went on the wire.
 *
 * What it does not reach: `extension.ts`, which `extension.e2e.test.ts` activates over a fake
 * editor, and the window that draws all this, which only a real editor has.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { createHash } from "node:crypto";

import {
  ServiceResultJson,
  WORKSPACE_SHOW_METHOD,
  classifyWorkspaceShow,
} from "../../activation/detect";
import { ServiceProvider, WorkspaceService, WorkspaceSession } from "../../activation/workbench";
import { JsonObject } from "../../protocol/framing";
import { ServiceProcessPool } from "../../service/process";
import { ArtifactDocumentProvider } from "../../views/artifactDocuments";
import { parseArtifactUri } from "../../views/artifactUri";
import { IntakeViewProvider } from "../../views/intakeView";
import { PlanArtifact, PlanViewProvider } from "../../views/planView";
import { ScopeViewProvider } from "../../views/scopeView";
import { WorkspaceViewProvider } from "../../views/workspaceView";
import {
  applyEnvironment,
  buildFixtureWorkspace,
  resolveCliInvocation,
  resolveSeededCommand,
  resolveServiceConfiguration,
} from "../support/fixture-workspace";
import { withoutComments } from "../support/module-specifiers";
import { packageRoot, typeScriptSourcesUnder } from "../support/package-tree";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";
import { flatten, named } from "../support/view-nodes";

/** A real service does real work: a handshake and five protocol reads are not instant. */
const FLOW_TIMEOUT_MS = 180_000;

/** The CLI's name for the read-only plan view, which is `plan.show` on the wire. */
const RENAMED_AWAY_METHOD = "plan.review";

/** Every file under `root`, as `relative path -> SHA-256`, so "nothing was written" is checkable. */
function treeDigests(root: string): Record<string, string> {
  const digests: Record<string, string> = {};
  const walk = (directory: string): void => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true }).sort((a, b) =>
      a.name < b.name ? -1 : 1,
    )) {
      const full = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.isFile()) {
        const relative = path.relative(root, full).split(path.sep).join("/");
        digests[relative] = createHash("sha256").update(fs.readFileSync(full)).digest("hex");
      }
    }
  };
  walk(root);
  return digests;
}

/**
 * A `ServiceProvider` that is the real pool, plus a note of every method that went on the wire.
 *
 * The point is that "read-only" becomes an observation rather than an inference: whatever the view
 * layer decides to ask for, the list below is what the server was actually asked.
 */
class RecordingServices implements ServiceProvider {
  readonly methodsCalled: string[] = [];
  private readonly pool: ServiceProcessPool;

  constructor(pool: ServiceProcessPool) {
    this.pool = pool;
  }

  forWorkspace(root: string): WorkspaceService {
    const service = this.pool.forWorkspace(root);
    const recorded = this.methodsCalled;
    return {
      start: async (): Promise<readonly string[]> => service.start(),
      supports: (method: string): boolean => service.supports(method),
      call: async (method: string, params?: JsonObject): Promise<JsonObject> => {
        recorded.push(method);
        return service.call(method, params);
      },
      dispose: async (): Promise<void> => service.dispose(),
    };
  }

  async closeWorkspace(root: string): Promise<void> {
    return this.pool.closeWorkspace(root);
  }

  async dispose(): Promise<void> {
    return this.pool.dispose();
  }
}

describe("the M2Db exit condition: a workspace opened, validated and inspected end to end", function () {
  // One ordered scenario, deliberately: the cases below share a session and a recording provider,
  // and the last two -- "asked the server for the five read-only methods and for nothing else"
  // and "left every byte of the workspace exactly as the CLI built it" -- are claims about *the
  // whole flow*, so they read what the earlier cases put on the wire and on disk. Run one of
  // these in isolation and those fail rather than passing vacuously, which is the right way round.
  this.timeout(FLOW_TIMEOUT_MS);

  let services: RecordingServices;
  let session: WorkspaceSession;
  let digestsBefore: Record<string, string>;
  let root: string;
  let parent: string | undefined;
  let restoreEnv: (() => void) | undefined;

  before(function () {
    const configuration = resolveServiceConfiguration();
    restoreEnv = applyEnvironment(configuration.env);
    const command = resolveSeededCommand(configuration);
    ({ root, parent } = buildFixtureWorkspace(resolveCliInvocation()));

    digestsBefore = treeDigests(root);
    services = new RecordingServices(new ServiceProcessPool({ command, notify: () => undefined }));
    session = new WorkspaceSession({ root, folderPath: root, usable: true, problem: null }, services);
  });

  after(async function () {
    // Every step optional: a `before` that threw early leaves these undefined, and a teardown that
    // failed on top of it would bury the message that says what to install.
    await (session as WorkspaceSession | undefined)?.dispose();
    await (services as RecordingServices | undefined)?.dispose();
    restoreEnv?.();
    if (parent !== undefined) {
      fs.rmSync(parent, { recursive: true, force: true });
    }
  });

  it("opens the folder by asking the service, not by looking for a file called workspace.yaml", async function () {
    // Task 4's rule, observed against a real workspace and through the path that *ships*: the
    // workspace view reads `workspace.show` and hands the answer to `classifyWorkspaceShow`,
    // which is the only implementation of "is this an assessment workspace?" in this client.
    // That filename is common enough that its presence proves nothing, and the service already
    // answers the question authoritatively.
    const reading = await session.service().call(WORKSPACE_SHOW_METHOD);
    const detection = classifyWorkspaceShow(session.root, reading as unknown as ServiceResultJson);

    assert.equal(detection.kind, "assessment-workspace", JSON.stringify(detection));
    assert.equal(detection.root, root);
    assert.deepEqual(services.methodsCalled, ["workspace.show"]);

    // And the shipping view reaches the same conclusion from the same reading. The reading is
    // the only input: `unit/activation.test.ts` pins the rule itself, and the scan below is what
    // makes "no filename anywhere" a property of the source rather than of this one run.
    const view = new WorkspaceViewProvider([session]);
    await view.refresh();
    assert.notEqual(view.models[0]?.state, "not-an-assessment-workspace");

    for (const file of typeScriptSourcesUnder(path.join(packageRoot(), "src", "views"))) {
      const source = withoutComments(fs.readFileSync(file, "utf8"));
      assert.ok(
        !source.includes("workspace.yaml"),
        `${file} names the filename this client decided not to look for`,
      );
    }
  });

  it("validates it, and shows the validation beside the descriptor rather than instead of it", async function () {
    const workspaceView = new WorkspaceViewProvider([session]);
    await workspaceView.refresh();
    const model = workspaceView.models[0];
    assert.ok(model !== undefined);

    assert.ok(
      ["valid", "issues", "locked"].includes(model.state),
      `the fixture workspace did not open: ${model.state}`,
    );
    const show = named(model.nodes, "workspace.show");
    const validate = named(model.nodes, "workspace.validate");
    assert.equal(named(show.children, "root").description, root);
    // Three of `workspace.validate`'s own keys, read off the response rather than off a fixed
    // list. `lock_holder` is deliberately not among them: it is present only when a lock is held,
    // and this workspace is nobody's -- asserting it here would make the case about the fixture.
    for (const key of ["workspace", "frozen_bundle_present", "repairs_available"]) {
      assert.ok(
        validate.children.some((child) => child.label === key),
        `${key} is missing from the validation subtree`,
      );
    }
  });

  it("inspects the imported profile and the scope resolved from it", async function () {
    const intake = new IntakeViewProvider([session]);
    const scope = new ScopeViewProvider([session]);
    await intake.refresh();
    await scope.refresh();

    const profile = intake.models[0];
    assert.ok(profile !== undefined);
    assert.equal(profile.state, "imported", JSON.stringify(profile.issues));
    assert.ok(profile.profileId.length > 0);
    assert.ok(profile.contentHash.length > 0);

    const resolved = scope.models[0];
    assert.ok(resolved !== undefined);
    assert.equal(resolved.state, "resolved", JSON.stringify(resolved.issues));
    const scopeNode = named(named(resolved.nodes, "scope.show").children, "scope");
    for (const key of ["layers_in_scope", "per_layer_operations", "applicable_criteria", "applicable_gates"]) {
      assert.ok(
        scopeNode.children.some((child) => child.label === key),
        `${key} is missing from the scope subtree`,
      );
    }
  });

  it("shows the built plan and opens one of its artifacts as a read-only document", async function () {
    const plan = new PlanViewProvider([session]);
    await plan.refresh();
    const model = plan.models[0];
    assert.ok(model !== undefined);

    assert.ok(
      ["built", "reviewed", "frozen", "issues"].includes(model.state),
      `the fixture's plan was not built: ${model.state}`,
    );
    assert.ok(model.artifacts.length > 0, "plan.show carried no artifacts");

    const openable = flatten(model.nodes).filter((node) => node.open !== undefined);
    assert.equal(
      openable.length,
      model.artifacts.length,
      "every artifact the service sent must be openable, and nothing else may be",
    );

    const documents = new ArtifactDocumentProvider(plan);
    for (const node of openable) {
      const uri = node.open as string;
      const identity = parseArtifactUri(uri);
      assert.ok(identity !== null, `${uri} does not name an artifact`);
      assert.equal(identity.root, root);

      const document = documents.document(uri);
      assert.equal(document.state, "artifact", `${identity.name}: ${document.text.slice(0, 200)}`);
      // The digest is the service's, repeated. A client that recomputed one would be running an
      // integrity check of its own -- and the unit tier's scan says it cannot, while this says it
      // does not.
      const entry: PlanArtifact | undefined = model.artifacts.find(
        (each) => each.name === identity.name,
      );
      assert.ok(entry !== undefined);
      assert.equal(document.contentHash, entry.contentHash);
      assert.deepEqual(JSON.parse(document.text), entry.content);
    }
  });

  it("asked the server for the five read-only methods and for nothing else", async function () {
    // The flow's own record of what actually went on the wire. This is what makes "no mutating
    // operation is reachable" an observation rather than an inference from a source scan: the
    // views chose what to ask for, and this is what they asked.
    const asked = [...new Set(services.methodsCalled)].sort();

    assert.deepEqual(asked, [...V1_READ_ONLY_METHODS].sort());
    for (const method of [...M2DC_MUTATING_METHODS, RENAMED_AWAY_METHOD]) {
      assert.ok(!services.methodsCalled.includes(method), method);
    }
  });

  it("left every byte of the workspace exactly as the CLI built it", async function () {
    // "Without hand-editing JSON/YAML" is the exit condition's own phrase, and this is the
    // strongest form of it available: the whole flow above ran against a real service over a real
    // workspace, and the workspace is unchanged, file for file and byte for byte.
    assert.deepEqual(treeDigests(root), digestsBefore);
    assert.ok(Object.keys(digestsBefore).length > 0, "the fixture workspace held no files to compare");
  });
});

