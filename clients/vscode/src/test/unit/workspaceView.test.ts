/**
 * The workspace view (M2Db-2, Task 6).
 *
 * The first view the assessor actually looks at, and the first place this extension could stop
 * being a thin client. Four properties are asserted here rather than left to the Extension Host,
 * because every one of them is a property of a *pure* mapping and none of them needs an editor:
 *
 * * **Every key the service sent is rendered, derived from the response.** `objects` and
 *   `last_operation.detail` are open-ended mappings on the service side, so a view written against
 *   a hard-coded key list would silently drop whatever M2Dc adds. The known keys fix the *order*;
 *   they never fix the *set*.
 * * **Issues render as issues, and never instead of data.** `workspace.validate` returns
 *   `Result(data=..., issues=...)` -- `data` *alongside* its issues -- so a view that emptied itself
 *   on failure would hide the descriptor exactly when the assessor needs to read it.
 * * **The states are distinguishable.** Rows 3, 7, 8, 9 and 10 of the plan's state table are this
 *   task's, and each one is a different `state` on the model plus a different leading node in the
 *   tree, so Task 12 has something to walk rather than a screenshot to squint at.
 * * **No mutating method is reachable.** Asserted against `src/test/support/protocol-methods.ts`,
 *   the shared list, in both directions: what the provider *names* and what it actually *calls*.
 *
 * The fixtures below are captured protocol responses, not a live service: the mapping is pure and
 * deserves fast deterministic tests. Their shapes are the service's own --
 * `_workspace_descriptor` (`tools/assessment/workbench/workspace.py`), `validate_workspace`'s four
 * keys, `lock.py`'s `_LOCK_FIELDS`, and `Issue.to_json()` (`tools/assessment/workbench/errors.py`).
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { ServiceResultJson } from "../../activation/detect";
import { JsonObject } from "../../protocol/framing";
import { askMethod, issueNodes, resultNodes } from "../../views/model";
import {
  WORKSPACE_NO_WORKSPACE_NODE_ID,
  WORKSPACE_SHOW_KEYS,
  WORKSPACE_VALIDATE_KEYS,
  WORKSPACE_VIEW_ID,
  WORKSPACE_VIEW_METHODS,
  WorkspaceViewModel,
  WorkspaceViewProvider,
  workspaceViewModel,
} from "../../views/workspaceView";
import { vsCodeImports, withoutComments } from "../support/module-specifiers";
import { packageManifest } from "../support/extension-host";
import { packageRoot } from "../support/package-tree";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";
import { FakeService, failed, issue, ok, workspace } from "../support/view-fixtures";
import { labels, nodeById } from "../support/view-nodes";

/** The root every fixture describes -- absolute and already resolved, as protocol §3.2 requires. */
const ROOT = "/srv/assessments/epb-alpha";

/**
 * `workspace.show`'s `data`: the workspace descriptor, all five keys.
 *
 * `objects` is a **mapping** of name to workspace-relative path, not a list, and `last_operation` is
 * either `null` or the five-key operation record `assessment-workspace.schema.json` pins.
 */
function descriptor(overrides: Record<string, unknown> = {}): JsonObject {
  return {
    root: ROOT,
    workspace_version: 1,
    status: "plan-generated",
    objects: {
      sut_profile: "intake/sut_profile-1f2e3d.json",
      assessment_plan: "generated/assessment_plan-9a8b7c.json",
    },
    last_operation: {
      operation_id: "op-eb59d993731a4435b5ed4ebf272e0d74",
      operation_type: "plan-built",
      actor: "assessor@example.test",
      occurred_at: "2026-07-30T21:56:26.674348Z",
      detail: { profile_id: "profile-0001", artifact_count: 6 },
    },
    ...overrides,
  } as JsonObject;
}

/** `workspace.validate`'s `data`: the nested descriptor plus its own three keys. */
function validation(overrides: Record<string, unknown> = {}): JsonObject {
  return {
    workspace: descriptor(),
    frozen_bundle_present: false,
    repairs_available: [],
    lock_holder: null,
    ...overrides,
  } as JsonObject;
}

/** A model built from two already-captured responses, which is the whole of this view's input. */
function model(
  show: ServiceResultJson,
  validate: ServiceResultJson,
): WorkspaceViewModel {
  return workspaceViewModel({
    root: ROOT,
    show: { kind: "answered", method: "workspace.show", result: show },
    validate: { kind: "answered", method: "workspace.validate", result: validate },
  });
}

/** The healthy workspace: both methods answered, no issues, nothing locked. */
function healthy(): WorkspaceViewModel {
  return model(ok(descriptor()), ok(validation()));
}

/** A service that answers both of this view's methods with the healthy fixtures. */
function healthyService(): FakeService {
  const service = new FakeService();
  service.answers.set("workspace.show", ok(descriptor()));
  service.answers.set("workspace.validate", ok(validation()));
  return service;
}

interface Manifest {
  contributes?: { views?: Record<string, ReadonlyArray<{ id?: unknown; name?: unknown }>> };
}

function manifest(): Manifest {
  return packageManifest() as unknown as Manifest;
}

describe("the workspace view's contribution", () => {
  it("declares itself under the XAVET container the manifest already carries", () => {
    const views = manifest().contributes?.views ?? {};
    const container = views["xavet"] ?? [];

    const entry = container.find((each) => each.id === WORKSPACE_VIEW_ID);
    assert.ok(
      entry !== undefined,
      `no ${WORKSPACE_VIEW_ID} in ${container.map((each) => String(each.id)).join(", ")}`,
    );
    assert.equal(entry.name, "Workspace");
  });

  it("names only read-only methods, and never a mutating one", () => {
    // Read-only has to mean *unreachable*. The list is imported rather than restated: a guard
    // checking a copy written beside it would only be checking itself.
    for (const method of WORKSPACE_VIEW_METHODS) {
      assert.ok(V1_READ_ONLY_METHODS.includes(method), `${method} is not a v1.0 method`);
      assert.ok(!M2DC_MUTATING_METHODS.includes(method), `${method} is a mutating method`);
    }
    assert.deepEqual([...WORKSPACE_VIEW_METHODS], ["workspace.show", "workspace.validate"]);
  });

  it("keeps the view modules loadable in a tier where the editor API does not exist", () => {
    for (const name of ["model.ts", "workspaceView.ts"]) {
      const source = fs.readFileSync(path.join(packageRoot(), "src", "views", name), "utf8");
      assert.deepEqual(vsCodeImports(source), [], `${name} imports vscode`);
    }
  });

  it("is registered by extension.ts, so the contributed entry is not an empty promise", () => {
    // Non-vacuity for the contribution above. A `contributes.views` entry with no provider behind it
    // shows the assessor an empty panel and no explanation -- the same failure a contributed command
    // with no handler has, and the plan rules that one out by name.
    const source = withoutComments(fs.readFileSync(path.join(packageRoot(), "src", "extension.ts"), "utf8"));

    assert.match(source, /\bWorkspaceViewProvider\b/);
    assert.match(source, /\bWORKSPACE_VIEW_ID\b/);
    assert.match(source, /registerTreeDataProvider/);
    assert.ok(
      !source.includes(`"${WORKSPACE_VIEW_ID}"`),
      "extension.ts names the view id literally instead of importing it",
    );
  });

  it("defers the first read to the editor asking, so opening no view spawns no service", () => {
    // Task 4's "no service until a view actually needs one" is a claim about `Workbench`; the
    // adapter is where it could still be lost, by refreshing at registration time. VS Code calls
    // `getChildren` only once a view becomes visible, so the read hangs off that call.
    const source = withoutComments(fs.readFileSync(path.join(packageRoot(), "src", "extension.ts"), "utf8"));
    const adapter = source.slice(source.indexOf("function treeView"));

    assert.match(adapter, /getChildren[\s\S]*?firstRead \?\?= provider\.refresh\(\)/);
  });
});

describe("mapping workspace.show onto tree nodes", () => {
  it("renders all five descriptor keys, in the order the contract states them", () => {
    const nodes = resultNodes("show", ok(descriptor()), WORKSPACE_SHOW_KEYS);

    assert.deepEqual(
      nodes.map((node) => node.label),
      ["root", "workspace_version", "status", "objects", "last_operation"],
    );
  });

  it("shows scalars beside their key rather than as a child nobody expands", () => {
    const nodes = resultNodes("show", ok(descriptor()), WORKSPACE_SHOW_KEYS);

    const root = nodeById(nodes, "show/root");
    assert.ok(root !== undefined);
    assert.equal(root.description, ROOT);
    assert.deepEqual(root.children, []);
    assert.equal(nodeById(nodes, "show/workspace_version")?.description, "1");
    assert.equal(nodeById(nodes, "show/status")?.description, "plan-generated");
  });

  it("expands objects as the mapping it is, one child per tracked name", () => {
    // `objects` is `{name: workspace-relative path}` -- a mapping, never a list. A view that read it
    // as an array would render nothing at all and look merely empty.
    const nodes = resultNodes("show", ok(descriptor()), WORKSPACE_SHOW_KEYS);

    const objects = nodeById(nodes, "show/objects");
    assert.ok(objects !== undefined);
    assert.deepEqual(
      objects.children.map((child) => [child.label, child.description]),
      [
        ["sut_profile", "intake/sut_profile-1f2e3d.json"],
        ["assessment_plan", "generated/assessment_plan-9a8b7c.json"],
      ],
    );
  });

  it("renders every key the service sent, including ones no list here names", () => {
    // The known keys fix the *order*; they never fix the *set*. `objects` and `last_operation.detail`
    // are open-ended on the service side, and M2Dc may add a sixth descriptor key -- which must
    // appear rather than vanish into a hard-coded five.
    const extended = descriptor({ future_key: "a value M2Db-2 never heard of" });

    const nodes = resultNodes("show", ok(extended), WORKSPACE_SHOW_KEYS);

    assert.deepEqual(
      nodes.map((node) => node.label),
      ["root", "workspace_version", "status", "objects", "last_operation", "future_key"],
    );
  });

  it("renders the operation record's free-form detail rather than summarizing it", () => {
    const nodes = resultNodes("show", ok(descriptor()), WORKSPACE_SHOW_KEYS);

    const detail = nodeById(nodes, "show/last_operation/detail");
    assert.ok(detail !== undefined);
    assert.deepEqual(
      detail.children.map((child) => [child.label, child.description]),
      [
        ["profile_id", "profile-0001"],
        ["artifact_count", "6"],
      ],
    );
  });

  it("renders a null last_operation as null rather than as an absent key", () => {
    const nodes = resultNodes("show", ok(descriptor({ last_operation: null })), WORKSPACE_SHOW_KEYS);

    const last = nodeById(nodes, "show/last_operation");
    assert.ok(last !== undefined);
    assert.equal(last.description, "null");
    assert.deepEqual(last.children, []);
  });
});

describe("mapping workspace.validate onto tree nodes", () => {
  it("renders its four keys, the descriptor nested under workspace", () => {
    const nodes = resultNodes("validate", ok(validation()), WORKSPACE_VALIDATE_KEYS);

    assert.deepEqual(
      nodes.map((node) => node.label),
      ["workspace", "frozen_bundle_present", "repairs_available", "lock_holder"],
    );
    assert.deepEqual(
      nodeById(nodes, "validate/workspace")?.children.map((child) => child.label),
      ["root", "workspace_version", "status", "objects", "last_operation"],
    );
  });

  it("shows a present frozen bundle and the repairs the service says are available", () => {
    const data = validation({
      frozen_bundle_present: true,
      repairs_available: ["missing-audit-entry", "stale-frozen-status"],
    });

    const nodes = resultNodes("validate", ok(data), WORKSPACE_VALIDATE_KEYS);

    assert.equal(nodeById(nodes, "validate/frozen_bundle_present")?.description, "true");
    const repairs = nodeById(nodes, "validate/repairs_available");
    assert.ok(repairs !== undefined);
    assert.deepEqual(
      repairs.children.map((child) => child.description),
      ["missing-audit-entry", "stale-frozen-status"],
    );
  });

  it("shows an empty repair list as empty rather than as nothing at all", () => {
    const nodes = resultNodes("validate", ok(validation()), WORKSPACE_VALIDATE_KEYS);

    const repairs = nodeById(nodes, "validate/repairs_available");
    assert.ok(repairs !== undefined);
    assert.deepEqual(repairs.children, []);
    assert.match(repairs.description, /empty/i);
  });

  it("renders the lock holder record the service returned, all three fields", () => {
    const holder = { pid: 4321, hostname: "some-other-host", acquired_at: "2026-07-28T09:00:00Z" };

    const nodes = resultNodes("validate", ok(validation({ lock_holder: holder })), WORKSPACE_VALIDATE_KEYS);

    assert.deepEqual(
      nodeById(nodes, "validate/lock_holder")?.children.map((child) => [child.label, child.description]),
      [
        ["pid", "4321"],
        ["hostname", "some-other-host"],
        ["acquired_at", "2026-07-28T09:00:00Z"],
      ],
    );
  });
});

describe("issues", () => {
  it("renders each issue's code, message and location", () => {
    const nodes = issueNodes("validate", [
      issue("missing-tracked-object", "objects[sut_profile] names a file that does not exist", "objects.sut_profile"),
    ]);

    assert.equal(nodes.length, 1);
    const only = nodes[0];
    assert.ok(only !== undefined);
    assert.equal(only.kind, "issue");
    assert.equal(only.label, "missing-tracked-object");
    assert.equal(only.description, "objects[sut_profile] names a file that does not exist");
    assert.match(only.tooltip, /objects\.sut_profile/);
  });

  it("says workspace-wide for an issue whose location is the empty string", () => {
    // `Issue.to_json()` always emits `location`, and `""` means the problem is the workspace itself.
    // Rendering an empty string would look like a missing value rather than a stated one.
    const nodes = issueNodes("validate", [issue("audit-log-corrupt", "the audit log is not readable")]);

    assert.match(String(nodes[0]?.tooltip), /workspace-wide/i);
  });

  it("renders issues alongside data, never instead of it", () => {
    // `validate_workspace` returns `Result(data=..., issues=...)`. A view that emptied itself on
    // failure would hide the descriptor at the exact moment the assessor needs to read it.
    const answer = failed(
      validation(),
      issue("stale-frozen-status", "the workspace claims frozen but no bundle was adopted"),
    );

    const nodes = resultNodes("validate", answer, WORKSPACE_VALIDATE_KEYS);

    assert.deepEqual(
      nodes.map((node) => node.label),
      ["workspace", "frozen_bundle_present", "repairs_available", "lock_holder", "Issues (1)"],
    );
    assert.equal(nodeById(nodes, "validate/workspace")?.children.length, 5);
  });

  it("renders nothing extra when a result carries no issues", () => {
    const nodes = resultNodes("validate", ok(validation()), WORKSPACE_VALIDATE_KEYS);

    assert.ok(!nodes.some((node) => node.kind === "issue" || node.label.startsWith("Issues")));
  });

  it("still renders the issues when a failed result carries no data at all", () => {
    // `workspace.show` answers `data: null` on every load failure, so the issues are the only thing
    // there is to show -- and dropping them would leave a view that is merely blank.
    const answer = failed(null, issue("workspace-not-found", "no assessment workspace at /nowhere"));

    const nodes = resultNodes("show", answer, WORKSPACE_SHOW_KEYS);

    assert.equal(nodes.length, 1);
    assert.equal(nodes[0]?.label, "Issues (1)");
    assert.equal(nodes[0]?.children[0]?.label, "workspace-not-found");
  });

  it("keeps its ids clear of a data key that happens to be called issues", () => {
    // The issues group is a heading this view invented, and `resultNodes` renders every key the
    // service sent -- including ones no list here names. A `data` key literally named `issues` would
    // therefore be rendered beside the group, and a shared id prefix would give the two the same
    // `TreeItem.id`, which VS Code rejects outright. No v1.0 method sends that key; this module's
    // stated design is that it does not get to rely on that.
    const answer = failed(
      descriptor({ issues: ["one the service put in data", "and another"] }),
      issue("stale-frozen-status", "the workspace claims frozen but no bundle was adopted"),
      issue("audit-log-corrupt", "the audit log is not readable"),
    );

    const nodes = resultNodes("show", answer, WORKSPACE_SHOW_KEYS);

    const field = nodeById(nodes, "show/issues");
    assert.ok(field !== undefined, "the data key is rendered rather than dropped");
    assert.equal(field.kind, "field");
    assert.equal(field.children.length, 2);
    const group = nodes.find((node) => node.kind === "group");
    assert.ok(group !== undefined, "the issues the service reported are rendered too");
    assert.equal(group.label, "Issues (2)");
    assert.notEqual(group.id, field.id);

    const ids = [...nodes, ...nodes.flatMap((node) => node.children)].map((node) => node.id);
    assert.equal(new Set(ids).size, ids.length, `duplicate TreeItem id among ${ids.join(", ")}`);
  });
});

describe("the states the workspace view distinguishes", () => {
  it("says there is no workspace when the window holds none", () => {
    // Row 3 of the plan's state table.
    const empty = workspaceViewModel(null);

    assert.equal(empty.state, "no-workspace");
    assert.equal(empty.root, null);
    assert.equal(empty.nodes[0]?.id, WORKSPACE_NO_WORKSPACE_NODE_ID);
    assert.match(String(empty.nodes[0]?.description), /open/i);
  });

  it("reports a valid workspace as valid", () => {
    // Row 7.
    const view = healthy();

    assert.equal(view.state, "valid");
    assert.equal(view.root, ROOT);
    assert.deepEqual(view.issues, []);
    assert.ok(labels(view.nodes).includes("workspace_version"));
  });

  it("reports a workspace with validation issues, and still renders its data", () => {
    // Row 8. Both halves matter: the state has to change *and* the descriptor has to stay.
    const problem = issue("missing-tracked-object", "generated/assessment_plan-9a8b7c.json is missing", "objects.assessment_plan");

    const view = model(ok(descriptor()), failed(validation(), problem));

    assert.equal(view.state, "issues");
    assert.deepEqual(view.issues, [problem]);
    assert.ok(labels(view.nodes).includes("missing-tracked-object"));
    assert.ok(labels(view.nodes).includes("last_operation"), "the descriptor vanished with the issue");
  });

  it("reports a locked workspace, naming who holds the lock", () => {
    // Row 9. A lock holder is never an `Issue` on the service side -- another process working is not
    // a workspace problem -- so a view that only watched `issues` would never mention it.
    const holder = { pid: 4321, hostname: "some-other-host", acquired_at: "2026-07-28T09:00:00Z" };

    const view = model(ok(descriptor()), ok(validation({ lock_holder: holder })));

    assert.equal(view.state, "locked");
    assert.deepEqual(view.lockHolder, holder);
    assert.match(String(view.nodes[0]?.description), /some-other-host/);
  });

  it("keeps a lock visible even when the workspace also has issues", () => {
    // Priority, stated: a held lock means another process is mid-operation, so what validation
    // reports may be transient and the lock is what the assessor must read first. The issues are
    // still rendered -- only the headline changes.
    const holder = { pid: 4321, hostname: "some-other-host", acquired_at: "2026-07-28T09:00:00Z" };
    const problem = issue("unaudited-prior-operation", "the last operation has no audit entry");

    const view = model(ok(descriptor()), failed(validation({ lock_holder: holder }), problem));

    assert.equal(view.state, "locked");
    assert.deepEqual(view.issues, [problem]);
    assert.ok(labels(view.nodes).includes("unaudited-prior-operation"));
  });

  it("surfaces a frozen bundle and available repairs without calling either a state", () => {
    // Row 10 is a pair of *fields*, not a lifecycle state: a workspace can be perfectly valid and
    // still have a frozen bundle, and `repairs_available` is a list of what `workspace repair`
    // would do -- which M2Db cannot run at all.
    const data = validation({ frozen_bundle_present: true, repairs_available: ["missing-audit-entry"] });

    const view = model(ok(descriptor()), ok(data));

    assert.equal(view.state, "valid");
    assert.equal(view.frozenBundlePresent, true);
    assert.deepEqual(view.repairsAvailable, ["missing-audit-entry"]);
  });

  it("reports a folder the service would not open as not an assessment workspace", () => {
    // Row 2, which Task 4 owns as a *detection* -- restated here because the view is where the
    // assessor reads it, and `workspace.show` answering `ok: false` is the same authority.
    const refusal = failed(null, issue("workspace-not-found", "no assessment workspace at /srv/nope", "workspace.yaml"));

    const view = model(refusal, refusal);

    assert.equal(view.state, "not-an-assessment-workspace");
    assert.ok(labels(view.nodes).includes("workspace-not-found"));
  });

  it("reports a service that could not be reached as unavailable, not as an empty workspace", () => {
    // Rows 4 and 6. An unresolvable executable and a dead process both arrive here as a failed
    // outcome, and a view that rendered them as "no data" would be telling the assessor the
    // workspace is empty.
    const view = workspaceViewModel({
      root: ROOT,
      show: { kind: "failed", method: "workspace.show", message: "No XAVET service executable could be found." },
      validate: { kind: "failed", method: "workspace.validate", message: "No XAVET service executable could be found." },
    });

    assert.equal(view.state, "service-unavailable");
    assert.match(String(view.nodes[0]?.description), /No XAVET service executable/);
  });

  it("reports a method the server never advertised as unsupported rather than calling it", () => {
    // Its own state, and not `valid`. Extensibility rule 5 exists for a server advertising fewer
    // than v1.0's five methods, and a headline reading "Valid" over a tree saying the method was
    // never called is the one reading an assessor must not be given.
    const view = workspaceViewModel({
      root: ROOT,
      show: { kind: "answered", method: "workspace.show", result: ok(descriptor()) },
      validate: { kind: "unsupported", method: "workspace.validate", message: 'the service did not advertise "workspace.validate"' },
    });

    assert.equal(view.state, "unsupported");
    assert.match(String(view.nodes[0]?.description), /did not advertise/);
    assert.ok(labels(view.nodes).some((label) => label.includes("workspace.validate")));
  });

  it("says the same when it is workspace.show that was never advertised", () => {
    // The half that had no case at all, and the reason the missing union member went unnoticed:
    // with neither method advertised the view used to answer "Valid" with an empty status.
    const view = workspaceViewModel({
      root: ROOT,
      show: { kind: "unsupported", method: "workspace.show", message: 'the service did not advertise "workspace.show"' },
      validate: { kind: "unsupported", method: "workspace.validate", message: 'the service did not advertise "workspace.validate"' },
    });

    assert.equal(view.state, "unsupported");
    // The same label the other three views use for the same state: one state, one name, whichever
    // panel the assessor is looking at.
    assert.equal(view.nodes[0]?.label, "Method unavailable");
  });

  it("ranks service-unavailable above unsupported", () => {
    // A dead service and an unadvertised method are both "nothing was read", but the first
    // describes the machine and is what the assessor has to fix; it outranks.
    const view = workspaceViewModel({
      root: ROOT,
      show: { kind: "failed", method: "workspace.show", message: "spawn ENOENT" },
      validate: { kind: "unsupported", method: "workspace.validate", message: "not advertised" },
    });

    assert.equal(view.state, "service-unavailable");
  });

  it("reports service-unavailable when it is only workspace.validate that failed", () => {
    // `decideState`'s first branch is a disjunction and the case that pinned it set *both* sides,
    // so mutating `||` to `&&` stayed green. This is the other half.
    const view = workspaceViewModel({
      root: ROOT,
      show: { kind: "answered", method: "workspace.show", result: ok(descriptor()) },
      validate: { kind: "failed", method: "workspace.validate", message: "the service exited" },
    });

    assert.equal(view.state, "service-unavailable");
    assert.match(String(view.nodes[0]?.description), /the service exited/);
  });

  it("gives every state a leading node so the tree itself says which one it is", () => {
    const seen = new Set<string>();
    for (const view of [
      workspaceViewModel(null),
      healthy(),
      model(ok(descriptor()), failed(validation(), issue("audit-log-corrupt", "unreadable"))),
      model(ok(descriptor()), ok(validation({ lock_holder: { pid: 1, hostname: "h", acquired_at: "t" } }))),
      model(failed(null, issue("workspace-not-found", "nope")), failed(null, issue("workspace-not-found", "nope"))),
    ]) {
      const headline = view.nodes[0];
      assert.ok(headline !== undefined, view.state);
      assert.equal(headline.kind, "notice");
      assert.ok(!seen.has(headline.label), `two states share the headline ${headline.label}`);
      seen.add(headline.label);
    }
  });
});

describe("asking a service for one method", () => {
  it("negotiates the session, checks the advertised list, then calls", async () => {
    const service = healthyService();

    const outcome = await askMethod(workspace(ROOT, service), "workspace.show");

    assert.equal(service.started, 1, "the handshake never happened, so there was no list to check");
    assert.deepEqual(service.calls, ["workspace.show"]);
    assert.ok(outcome.kind === "answered");
    assert.deepEqual(outcome.result.data, descriptor());
  });

  it("does not call a method the server never advertised", async () => {
    // Extensibility rule 5: the handshake's `methods` list is the only authority on what exists.
    // `server_version` gates nothing, here or anywhere else in this client.
    const service = healthyService();
    service.advertised = ["workspace.show"];

    const outcome = await askMethod(workspace(ROOT, service), "workspace.validate");

    assert.equal(outcome.kind, "unsupported");
    assert.deepEqual(service.calls, [], "a method the server never advertised was called anyway");
  });

  it("turns a service that could not be reached into an outcome rather than a rejection", async () => {
    const service = healthyService();
    service.failure = new Error("the XAVET service exited unexpectedly with code 1");

    const outcome = await askMethod(workspace(ROOT, service), "workspace.show");

    assert.equal(outcome.kind, "failed");
    assert.match(String(outcome.kind === "failed" ? outcome.message : ""), /exited unexpectedly/);
  });

  it("reports a reply that is not a service result rather than rendering its wreckage", async () => {
    const service = healthyService();
    service.answers.set("workspace.show", { notAResult: true } as unknown as ServiceResultJson);

    const outcome = await askMethod(workspace(ROOT, service), "workspace.show");

    assert.equal(outcome.kind, "failed");
  });
});

describe("the workspace view provider", () => {
  it("reads both of its methods, for every workspace the window holds", async () => {
    const alpha = healthyService();
    const beta = healthyService();
    const provider = new WorkspaceViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);

    await provider.refresh();

    assert.deepEqual(alpha.calls, ["workspace.show", "workspace.validate"]);
    assert.deepEqual(beta.calls, ["workspace.show", "workspace.validate"]);
    assert.deepEqual(
      provider.models.map((each) => [each.root, each.state]),
      [
        ["/ws/alpha", "valid"],
        ["/ws/beta", "valid"],
      ],
    );
  });

  it("never asks for anything but its two read-only methods", async () => {
    // The claim the plan asks for, made against what the provider *did*, not only what it declares.
    const service = healthyService();
    const provider = new WorkspaceViewProvider([workspace(ROOT, service)]);

    await provider.refresh();

    // The exact list first: a `for` over `service.calls` is green on an empty `calls`, so a
    // provider that asked for nothing at all would have passed the loop below unchanged.
    assert.deepEqual(service.calls, [...WORKSPACE_VIEW_METHODS]);
    for (const method of service.calls) {
      assert.ok(!M2DC_MUTATING_METHODS.includes(method), `the provider called ${method}`);
      assert.ok(WORKSPACE_VIEW_METHODS.includes(method), `the provider called ${method}`);
    }
  });

  it("names no mutating method anywhere in its source", async () => {
    // Belt and braces, and cheap: the call-site assertion above only covers the paths a test drove.
    const source = fs.readFileSync(path.join(packageRoot(), "src", "views", "workspaceView.ts"), "utf8");

    for (const method of M2DC_MUTATING_METHODS) {
      assert.ok(!source.includes(method), `workspaceView.ts names the mutating method ${method}`);
    }
  });

  it("shows the no-workspace state before anything has been read", () => {
    const provider = new WorkspaceViewProvider([]);

    assert.deepEqual(provider.getChildren().map((node) => node.id), [WORKSPACE_NO_WORKSPACE_NODE_ID]);
  });

  it("hands the tree out one level at a time, children by node", async () => {
    const provider = new WorkspaceViewProvider([workspace(ROOT, healthyService())]);
    await provider.refresh();

    const top = provider.getChildren();
    const show = top.find((node) => node.label === "workspace.show");
    assert.ok(show !== undefined);
    assert.deepEqual(
      provider.getChildren(show).map((node) => node.label),
      ["root", "workspace_version", "status", "objects", "last_operation"],
    );
  });

  it("groups a multi-root window by workspace so neither hides the other", async () => {
    const alpha = healthyService();
    const beta = healthyService();
    beta.answers.set("workspace.show", failed(null, issue("workspace-not-found", "no workspace at /ws/beta")));
    const provider = new WorkspaceViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);

    await provider.refresh();

    assert.deepEqual(
      provider.getChildren().map((node) => node.label),
      ["/ws/alpha", "/ws/beta"],
    );
    assert.deepEqual(
      provider.models.map((each) => each.state),
      ["valid", "not-an-assessment-workspace"],
    );
  });

  it("tells its listeners once per refresh, and stops when they unsubscribe", async () => {
    const provider = new WorkspaceViewProvider([workspace(ROOT, healthyService())]);
    let changes = 0;
    const subscription = provider.onDidChange(() => {
      changes += 1;
    });

    await provider.refresh();
    assert.equal(changes, 1);

    subscription.dispose();
    await provider.refresh();
    assert.equal(changes, 1, "a disposed listener was still called");
  });

  it("refreshes only the roots it was given, when it was given any", async () => {
    // What `commands/table.ts`'s `refresh(roots)` port hands over: a Refresh in a multi-root window
    // may legitimately concern one folder.
    const alpha = healthyService();
    const beta = healthyService();
    const provider = new WorkspaceViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);

    // A full refresh first, which is the state a scoped Refresh actually arrives in. Without it
    // `previous` is empty, the "keep what was not re-read" branch never runs, and deleting that
    // branch -- which would collapse a multi-root tree to the one folder that was named -- keeps
    // this case green.
    await provider.refresh();
    assert.equal(provider.models.length, 2);
    alpha.calls.length = 0;
    beta.calls.length = 0;

    await provider.refresh(["/ws/beta"]);

    assert.deepEqual(alpha.calls, []);
    assert.deepEqual(beta.calls, ["workspace.show", "workspace.validate"]);
    assert.deepEqual(
      provider.models.map((model) => model.root),
      ["/ws/alpha", "/ws/beta"],
      "a scoped refresh dropped the workspace it was not asked about",
    );
  });

  it("serializes overlapping refreshes rather than letting the last writer win", async () => {
    // The editor's deferred first read and the `xavet.refresh` command can arrive together. Two
    // overlapping passes would both snapshot the same models and race to assign them, so a partial
    // refresh landing last would drop the full one's freshly-read workspaces -- and the service
    // would be asked the same read-only methods twice at once.
    const alpha = healthyService();
    const beta = healthyService();
    const provider = new WorkspaceViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);

    await Promise.all([provider.refresh(), provider.refresh(["/ws/beta"])]);

    assert.deepEqual(
      provider.models.map((model) => model.root),
      ["/ws/alpha", "/ws/beta"],
    );
    // Two full reads of beta (one per pass) and exactly one of alpha: the passes did not interleave.
    assert.deepEqual(alpha.calls, ["workspace.show", "workspace.validate"]);
    assert.deepEqual(beta.calls, [
      "workspace.show",
      "workspace.validate",
      "workspace.show",
      "workspace.validate",
    ]);
  });

  it("lets one workspace fail without taking the other's view down", async () => {
    // `MethodViewProvider` reads the window's folders sequentially, and each workspace owns a
    // separate service; a refresh that let one rejection escape would blank every other
    // folder's panel. One provider per view, so the claim is made once per view.
    const alpha = healthyService();
    alpha.failure = new Error("No XAVET service executable could be found.");
    const provider = new WorkspaceViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", healthyService()),
    ]);

    await provider.refresh();

    assert.deepEqual(
      provider.models.map((each) => each.state),
      ["service-unavailable", "valid"],
    );
  });
});
