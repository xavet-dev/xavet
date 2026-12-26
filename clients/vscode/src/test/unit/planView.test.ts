/**
 * The plan view (M2Db-2, Task 8).
 *
 * The last of the four read-only projections, and the one with the most to get wrong. Six
 * properties are asserted here, and every one of them is a property of a pure mapping that needs no
 * editor:
 *
 * * **`artifacts` is a mapping keyed by artifact name, not an array.**
 *   `plan_service.get_plan_review_view` builds
 *   `{name: {"object", "path", "content_hash", "content"} for name in GENERATED_ARTIFACT_NAMES}`.
 *   `docs/assessor-workbench-cli.md` §4.2 states the same shape, and this suite pins it against a
 *   **captured** response rather than against the prose.
 * * **Every key present in `artifacts` is rendered, derived from the response.** The service's own
 *   name set is six today. The view must not be the thing that pins that number: a seventh
 *   generated artifact must appear in the tree the day the service starts sending one, and this
 *   suite states it by adding a name no constant here knows.
 * * **The plan-not-yet-built state is its own state.** `_inspect_plan` raises `plan-not-built` for a
 *   workspace that tracks none of the six, so the reading is a failed `Result` carrying **no data**
 *   -- an ordinary lifecycle state, not a broken workspace, exactly as `profile-not-imported` is in
 *   the intake and scope views. And "the plan is on record and could not be read"
 *   (`content-hash-mismatch`, `workspace-path-escape`) is a different thing to be told, so it is a
 *   different state, on the precedent Task 7 recorded.
 * * **Built and reviewed are distinguishable.** `review_plan` commits `status: "reviewed"` and
 *   `build_plan` re-applies `status: "plan-generated"` on **every** build including a rebuild, so
 *   the workspace's own `status` is the discriminant -- read, never inferred from the presence of a
 *   review record this view does not fetch.
 * * **Issues render alongside `data`, never instead of it.** `Result.ok` is *derived from* `issues`
 *   (`errors.py`), so a healthy bundle with one `projection-mismatch` arrives as `ok: false`
 *   **with data**. A view that emptied itself on `ok: false` would blank the review view at exactly
 *   the moment its whole purpose applies -- "a review view whose whole purpose is to show what is
 *   wrong would be useless if finding something wrong emptied it".
 * * **The view offers no confirm and no freeze.** Those are `plan.review.confirm` and `plan.freeze`,
 *   M2Dc's, and read-only has to mean *unreachable*: the names are imported from the shared support
 *   module rather than restated, the node shape carries no command, and the manifest contributes no
 *   such command.
 *
 * **The fixtures are captured protocol responses**, measured on 2026-08-22 by driving
 * `plan_service.build_plan` + `get_plan_review_view` (and then `review_plan`) over a workspace built
 * from `tools/assessment/fixtures/sut-profiles/incomplete-profile.yaml` and the committed `epb`
 * reference-input package -- not hand-written, and not a live service.
 * They live in `src/test/support/plan-fixture.ts` because Task 9's suite reads the same capture;
 * the artifact `content` trees are abridged to the keys these assertions read (the measured
 * response is 150 KB), and every key name, key order, status value, path shape and digest is the
 * service's own, verbatim.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { ServiceResultJson } from "../../activation/detect";
import { parseArtifactUri } from "../../views/artifactUri";
import {
  PLAN_SHOW_KEYS,
  PLAN_VIEW_ID,
  PLAN_VIEW_METHODS,
  PlanViewModel,
  PlanViewProvider,
  planViewModel,
} from "../../views/planView";
import { vsCodeImports, withoutComments } from "../support/module-specifiers";
import { packageManifest } from "../support/extension-host";
import { packageRoot } from "../support/package-tree";
import {
  PLAN_ARTIFACT_NAMES,
  PLAN_ARTIFACT_NAMES_WITH_SEVENTH,
  PLAN_CONTENT_HASHES,
  planArtifacts,
  planModel,
  planNotBuilt,
  planShowData,
} from "../support/plan-fixture";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";
import { FakeService, failed, issue, ok, workspace } from "../support/view-fixtures";
import { flatten, labels, nodeById } from "../support/view-nodes";

/** The root every fixture describes -- absolute and already resolved, as protocol §3.2 requires. */
const ROOT = "/srv/assessments/epb-alpha";

/** One plan model from the one measured capture, which is the whole of this view's input. */
function plan(result: ServiceResultJson): PlanViewModel {
  return planModel(ROOT, result);
}

/** A service whose workspace has a freshly built, never-reviewed bundle. */
function builtService(): FakeService {
  const service = new FakeService();
  service.answers.set("plan.show", ok(planShowData()));
  return service;
}

/** A service whose workspace has no plan at all -- the state a new workspace is in. */
function unbuiltService(): FakeService {
  const service = new FakeService();
  service.answers.set("plan.show", failed(null, planNotBuilt()));
  return service;
}

interface Manifest {
  contributes?: {
    views?: Record<string, ReadonlyArray<{ id?: unknown; name?: unknown }>>;
    commands?: ReadonlyArray<{ command?: unknown; title?: unknown }>;
  };
}

function manifest(): Manifest {
  return packageManifest() as unknown as Manifest;
}

/** The plan view's own source, for the guards that are properties of the text rather than a call. */
function planViewSource(): string {
  return fs.readFileSync(path.join(packageRoot(), "src", "views", "planView.ts"), "utf8");
}

describe("the plan view's contribution", () => {
  it("declares the plan entry under the XAVET container, after the other three", () => {
    // Last, because the container's order is the order the panels appear in and the plan is what an
    // assessor reads once intake and scope have answered.
    const container = manifest().contributes?.views?.["xavet"] ?? [];

    assert.deepEqual(
      container.map((each) => [each.id, each.name]),
      [
        ["xavet.workspace", "Workspace"],
        ["xavet.intake", "Intake"],
        ["xavet.scope", "Scope"],
        ["xavet.plan", "Plan"],
      ],
    );
  });

  it("names only the one read-only method, and never a mutating one", () => {
    for (const method of PLAN_VIEW_METHODS) {
      assert.ok(V1_READ_ONLY_METHODS.includes(method), `${method} is not a v1.0 method`);
      assert.ok(!M2DC_MUTATING_METHODS.includes(method), `${method} is a mutating method`);
    }
    assert.deepEqual([...PLAN_VIEW_METHODS], ["plan.show"]);
  });

  it("keeps the view module loadable in a tier where the editor API does not exist", () => {
    assert.deepEqual(vsCodeImports(planViewSource()), []);
  });

  it("is registered by extension.ts, so the contributed entry is not an empty promise", () => {
    const source = withoutComments(fs.readFileSync(path.join(packageRoot(), "src", "extension.ts"), "utf8"));

    assert.match(source, /\bPlanViewProvider\b/);
    assert.match(source, /\bPLAN_VIEW_ID\b/);
    assert.ok(
      !source.includes(`"${PLAN_VIEW_ID}"`),
      "extension.ts names the view id literally instead of importing it",
    );
  });
});

describe("mapping plan.show onto tree nodes", () => {
  it("renders all four keys, in the order the service builds them", () => {
    const view = plan(ok(planShowData()));

    assert.deepEqual(
      view.nodes[1]?.children.map((node) => node.label),
      ["status", "profile_id", "reference_id", "artifacts"],
    );
    assert.deepEqual([...PLAN_SHOW_KEYS], ["status", "profile_id", "reference_id", "artifacts"]);
  });

  it("shows the status, profile id and reference id beside their key", () => {
    const view = plan(ok(planShowData()));

    assert.equal(nodeById(view.nodes, `${ROOT}/plan.show/status`)?.description, "plan-generated");
    assert.equal(
      nodeById(view.nodes, `${ROOT}/plan.show/profile_id`)?.description,
      "fixture-incomplete-profile",
    );
    assert.equal(nodeById(view.nodes, `${ROOT}/plan.show/reference_id`)?.description, "epb");
    assert.equal(view.status, "plan-generated");
    assert.equal(view.profileId, "fixture-incomplete-profile");
    assert.equal(view.referenceId, "epb");
  });

  it("renders artifacts as a mapping keyed by artifact name, not as a list of positions", () => {
    // The shape that `docs/assessor-workbench-cli.md` §4.2 states, measured against the service:
    // `{name: {...}}`. A view that read it positionally would render
    // `[0]`, `[1]`, ... and the assessor would have to know the order to know what they are reading.
    const view = plan(ok(planShowData()));

    const mapping = nodeById(view.nodes, `${ROOT}/plan.show/artifacts`);
    assert.ok(mapping !== undefined);
    assert.deepEqual(
      mapping.children.map((child) => child.label),
      [...PLAN_ARTIFACT_NAMES],
    );
  });

  it("renders every key present in artifacts, including one no constant here names", () => {
    // The service's own name set is six today. The view must not be the thing that pins that
    // number: the day a seventh generated artifact ships, it appears rather than vanishing.
    const view = plan(ok(planShowData({ artifacts: planArtifacts(PLAN_ARTIFACT_NAMES_WITH_SEVENTH) })));

    assert.deepEqual(
      nodeById(view.nodes, `${ROOT}/plan.show/artifacts`)?.children.map((child) => child.label),
      [...PLAN_ARTIFACT_NAMES_WITH_SEVENTH],
    );
    assert.deepEqual(
      view.artifacts.map((each) => each.name),
      [...PLAN_ARTIFACT_NAMES_WITH_SEVENTH],
    );
  });

  it("carries each artifact's object, path and content hash from the service", () => {
    const view = plan(ok(planShowData()));

    for (const name of PLAN_ARTIFACT_NAMES) {
      const prefix = `${ROOT}/plan.show/artifacts/${name}`;
      assert.deepEqual(
        nodeById(view.nodes, prefix)?.children.map((child) => child.label),
        ["object", "path", "content_hash", "content"],
        name,
      );
      assert.equal(nodeById(view.nodes, `${prefix}/object`)?.description, name);
      assert.equal(
        nodeById(view.nodes, `${prefix}/content_hash`)?.description,
        PLAN_CONTENT_HASHES[name],
        name,
      );
      assert.match(String(nodeById(view.nodes, `${prefix}/path`)?.description), /^generated\//);

      const carried = view.artifacts.find((each) => each.name === name);
      assert.ok(carried !== undefined, name);
      assert.equal(carried.object, name);
      assert.equal(carried.contentHash, PLAN_CONTENT_HASHES[name]);
      assert.match(carried.path, /^generated\//);
    }
  });

  it("shows the content hash the service stated, even when it does not match the content", () => {
    // A view that recomputed the digest would "correct" this and the assertion above would pass
    // either way. `storage.content_digest` is the digest of record; a second implementation of an
    // integrity check in a thin client is exactly what is kept out.
    const wrong = "sha256:" + "0".repeat(64);
    const tampered = planArtifacts();
    (tampered["assessment_plan"] as Record<string, unknown>)["content_hash"] = wrong;

    const view = plan(ok(planShowData({ artifacts: tampered })));

    assert.equal(
      nodeById(view.nodes, `${ROOT}/plan.show/artifacts/assessment_plan/content_hash`)?.description,
      wrong,
    );
    assert.equal(
      view.artifacts.find((each) => each.name === "assessment_plan")?.contentHash,
      wrong,
    );
  });

  it("expands each artifact's content rather than summarizing it", () => {
    // An assessor cannot confirm what they cannot read, which is why the service carries the
    // documents themselves. Task 9 opens them as documents; the tree walks them here for free.
    const view = plan(ok(planShowData()));

    assert.deepEqual(
      nodeById(view.nodes, `${ROOT}/plan.show/artifacts/control_point_list/content`)?.children.map(
        (child) => child.label,
      ),
      ["assessment_plan_ref", "control_points"],
    );
    assert.equal(
      nodeById(
        view.nodes,
        `${ROOT}/plan.show/artifacts/control_point_list/content/control_points/0/scope/operation`,
      )?.description,
      "validate",
    );
  });

  it("renders every key the service sent at the top level, including one no list here names", () => {
    const view = plan(ok(planShowData({ future_key: "a value M2Db-2 never heard of" })));

    assert.deepEqual(
      view.nodes[1]?.children.map((node) => node.label),
      ["status", "profile_id", "reference_id", "artifacts", "future_key"],
    );
  });
});

describe("the states the plan view distinguishes", () => {
  it("says there is no workspace when the window holds none", () => {
    // Row 3.
    assert.equal(planViewModel(null).state, "no-workspace");
    assert.equal(planViewModel(null).root, null);
    assert.match(String(planViewModel(null).nodes[0]?.description), /open/i);
  });

  it("reports a plan that has not been built as its own state, not as a failure", () => {
    // Row 13. `_inspect_plan` raises `plan-not-built` before it reads anything, so the reading is a
    // failed `Result` with **no data**. A brand-new workspace is in this state; rendering it as an
    // error would say the workspace is broken when it is merely new.
    const view = plan(failed(null, planNotBuilt()));

    assert.equal(view.state, "not-built");
    assert.equal(view.nodes[0]?.kind, "notice");
    assert.match(String(view.nodes[0]?.label), /plan/i);
    assert.deepEqual(
      view.issues.map((each) => each.code),
      ["plan-not-built"],
      "the service's own issue was dropped on the way to the state",
    );
    assert.deepEqual(view.artifacts, []);
    assert.equal(view.status, "");
  });

  it("reports a bundle on record that could not be read as a different state again", () => {
    // The precedent Task 7 recorded: an empty workspace and a corrupted one are different things to
    // be told, and the service distinguishes them with its own code rather than leaving it guessed.
    const problem = issue(
      "content-hash-mismatch",
      "tracked object generated/assessment_plan-287c7d.json hashes to sha256:ab, but its path " +
        "claims sha256:287c7d; the file has been modified out of band or is corrupt",
      "objects.assessment_plan",
    );

    const view = plan(failed(null, problem));

    assert.equal(view.state, "unreadable");
    assert.deepEqual(view.issues, [problem]);
    assert.ok(labels(view.nodes).includes(problem.code));
  });

  it("distinguishes a built bundle from a reviewed one, by the status the service stated", () => {
    // Row 14. `build_plan` re-applies `plan-generated` on **every** build including a rebuild, and
    // `review_plan` commits `reviewed`; both are measured values, not inferences drawn here.
    const built = plan(ok(planShowData()));
    const reviewed = plan(ok(planShowData({ status: "reviewed" })));

    assert.equal(built.state, "built");
    assert.equal(reviewed.state, "reviewed");
    assert.notEqual(built.nodes[0]?.label, reviewed.nodes[0]?.label);
    assert.equal(built.status, "plan-generated");
    assert.equal(reviewed.status, "reviewed");
  });

  it("reports a frozen workspace as frozen rather than as merely reviewed", () => {
    // `freeze_plan` refuses without a prior *matching* review, so a frozen workspace has been
    // reviewed -- but it is past that, and saying "reviewed" would under-report what the service
    // stated. The status is read; nothing here ranks the lifecycle for itself.
    const view = plan(ok(planShowData({ status: "frozen" })));

    assert.equal(view.state, "frozen");
    assert.equal(view.status, "frozen");
  });

  it("renders issues alongside data, never instead of it", () => {
    // The measured shape: `Result.ok` is derived from `issues`, so a healthy bundle carrying one
    // `projection-mismatch` arrives as `ok: false` **with data**. A view that emptied itself here
    // would blank the review view at the moment its whole purpose applies.
    const problem = issue(
      "projection-mismatch",
      "the persisted control_point_list (sha256:14eb0450b93949dc564ed3e44d42cce3744f8a695b547bff5" +
        "cdfdcda8d04ac25) is not what this workspace's assessment_plan projects to " +
        "(sha256:80b210e2bd821ea6821446bf93498493144a31e85ad2f60e272f92e44f787bd4): it is stale, " +
        "or it was replaced out of band. Rebuild the plan before reviewing it.",
      "objects.control_point_list",
    );

    const view = plan(failed(planShowData(), problem));

    assert.equal(view.state, "issues");
    assert.deepEqual(view.issues, [problem]);
    assert.ok(
      flatten(view.nodes).some((node) => node.kind === "issue" && node.label === problem.code),
      "the issue was rendered as something other than an issue",
    );
    // And the descriptor is still all there.
    assert.deepEqual(
      view.artifacts.map((each) => each.name),
      [...PLAN_ARTIFACT_NAMES],
    );
    assert.equal(nodeById(view.nodes, `${ROOT}/plan.show/status`)?.description, "plan-generated");
    assert.equal(view.status, "plan-generated");
  });

  it("keeps the reviewed status readable even when the bundle also has problems", () => {
    // Row 14 does not stop applying because row 8's condition also holds: the headline says what is
    // wrong, and the lifecycle the service stated is still on the model and still in the tree.
    const view = plan(failed(planShowData({ status: "reviewed" }), issue("projection-mismatch", "stale")));

    assert.equal(view.state, "issues");
    assert.equal(view.status, "reviewed");
    assert.equal(nodeById(view.nodes, `${ROOT}/plan.show/status`)?.description, "reviewed");
  });

  it("reports a service that could not be reached as unavailable, not as a missing plan", () => {
    // Rows 4 and 6. "No plan has been built" would be a statement about the workspace this view
    // cannot make when the problem is the machine.
    const view = planViewModel({
      root: ROOT,
      show: { kind: "failed", method: "plan.show", message: "No XAVET service executable could be found." },
    });

    assert.equal(view.state, "service-unavailable");
    assert.match(String(view.nodes[0]?.description), /No XAVET service executable/);
  });

  it("reports a method the server never advertised without calling it", () => {
    const view = planViewModel({
      root: ROOT,
      show: { kind: "unsupported", method: "plan.show", message: 'the service did not advertise "plan.show"' },
    });

    assert.equal(view.state, "unsupported");
    assert.ok(labels(view.nodes).some((label) => label.includes("plan.show")));
  });

  it("gives every state a leading node so the tree itself says which one it is", () => {
    const views = [
      planViewModel(null),
      plan(ok(planShowData())),
      plan(ok(planShowData({ status: "reviewed" }))),
      plan(ok(planShowData({ status: "frozen" }))),
      plan(failed(planShowData(), issue("projection-mismatch", "stale"))),
      plan(failed(null, planNotBuilt())),
      plan(failed(null, issue("content-hash-mismatch", "corrupt"))),
      planViewModel({ root: ROOT, show: { kind: "failed", method: "plan.show", message: "gone" } }),
      planViewModel({ root: ROOT, show: { kind: "unsupported", method: "plan.show", message: "no" } }),
    ];

    const seen = new Set<string>();
    for (const view of views) {
      const headline = view.nodes[0];
      assert.ok(headline !== undefined, view.state);
      assert.equal(headline.kind, "notice");
      assert.ok(!seen.has(headline.label), `two states share the headline ${headline.label}`);
      seen.add(headline.label);
    }
    assert.equal(seen.size, views.length);
  });
});

describe("what the plan view does not offer", () => {
  it("names no mutating method anywhere in its source", () => {
    // Read-only has to mean *unreachable*, not merely unused. The list is imported rather than
    // restated: a guard checking a copy written beside it would only be checking itself.
    const source = planViewSource();

    for (const method of M2DC_MUTATING_METHODS) {
      assert.ok(!source.includes(method), `planView.ts names the mutating method ${method}`);
    }
  });

  it("produces no node carrying an action beyond opening a read-only document", () => {
    // A `TreeItem.command` is how a tree offers an action, and `extension.ts`'s adapter can only
    // set what a `ViewNode` carries. The **only** thing any node here carries beyond the six node
    // fields is Task 9's `open`, and that is not an action the extension chose: it is a URI under
    // this client's own read-only `xavet-artifact:` scheme, which the adapter hands to the editor's
    // built-in `vscode.open`. A confirm or a freeze could not be expressed this way at all.
    const NODE_FIELDS = ["children", "description", "id", "kind", "label", "tooltip"];

    for (const view of [
      plan(ok(planShowData())),
      plan(ok(planShowData({ status: "reviewed" }))),
      plan(failed(planShowData(), issue("projection-mismatch", "stale"))),
      plan(failed(null, planNotBuilt())),
      planViewModel(null),
    ]) {
      for (const node of flatten(view.nodes)) {
        assert.deepEqual(
          Object.keys(node)
            .filter((key) => key !== "open")
            .sort(),
          NODE_FIELDS,
          `${node.id} carries something beyond a node's six fields and its artifact URI`,
        );
        if (node.open !== undefined) {
          assert.deepEqual(
            parseArtifactUri(node.open),
            { root: ROOT, name: node.label },
            `${node.id} opens something that is not one of this workspace's artifacts`,
          );
        }
      }
    }
  });

  it("contributes no confirm or freeze command to the manifest", () => {
    // M2Dc's `plan.review.confirm` and `plan.freeze`. The command table is Task 5's and read-only;
    // this asserts Task 8 did not quietly add a fourth entry to it.
    const commands = manifest().contributes?.commands ?? [];

    assert.deepEqual(
      commands.map((each) => each.command),
      ["xavet.showWorkspace", "xavet.validateWorkspace", "xavet.refresh"],
    );
    for (const each of commands) {
      assert.ok(
        !/confirm|freeze|approve|review/i.test(`${String(each.command)} ${String(each.title)}`),
        `${String(each.command)} offers a confirmation affordance`,
      );
    }
  });
});

describe("the plan view provider", () => {
  it("reads its own single method, for every workspace the window holds", async () => {
    const alpha = builtService();
    const beta = unbuiltService();
    const provider = new PlanViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);

    await provider.refresh();

    assert.deepEqual(alpha.calls, ["plan.show"]);
    assert.deepEqual(beta.calls, ["plan.show"]);
    assert.deepEqual(
      provider.models.map((each) => [each.root, each.state]),
      [
        ["/ws/alpha", "built"],
        ["/ws/beta", "not-built"],
      ],
    );
  });

  it("never asks for anything but its own read-only method", async () => {
    // The claim the plan asks for, made against what the provider *did*, not only what it declares.
    const service = builtService();
    const provider = new PlanViewProvider([workspace(ROOT, service)]);

    await provider.refresh();

    // The exact list first: a `for` over `service.calls` is green on an empty `calls`, so a
    // provider that asked for nothing at all would have passed the loop below unchanged.
    assert.deepEqual(service.calls, [...PLAN_VIEW_METHODS]);
    for (const method of service.calls) {
      assert.ok(!M2DC_MUTATING_METHODS.includes(method), `the provider called ${method}`);
      assert.ok(PLAN_VIEW_METHODS.includes(method), `the provider called ${method}`);
    }
  });

  it("shows the no-workspace state before anything has been read", () => {
    const provider = new PlanViewProvider([]);

    assert.equal(provider.getChildren().length, 1);
    assert.equal(provider.getChildren()[0]?.kind, "notice");
  });

  it("hands the tree out one level at a time, children by node", async () => {
    const provider = new PlanViewProvider([workspace(ROOT, builtService())]);
    await provider.refresh();

    const method = provider.getChildren().find((node) => node.label === "plan.show");
    assert.ok(method !== undefined);
    assert.deepEqual(
      provider.getChildren(method).map((node) => node.label),
      ["status", "profile_id", "reference_id", "artifacts"],
    );
  });

  it("groups a multi-root window so one workspace's missing plan is not the other's", async () => {
    const provider = new PlanViewProvider([
      workspace("/ws/alpha", builtService()),
      workspace("/ws/beta", unbuiltService()),
    ]);

    await provider.refresh();

    assert.deepEqual(
      provider.getChildren().map((node) => node.label),
      ["/ws/alpha", "/ws/beta"],
    );
  });

  it("lets one workspace fail without taking the other's view down", async () => {
    // `MethodViewProvider` reads the window's folders sequentially, and each workspace owns a
    // separate service; a refresh that let one rejection escape would blank every other
    // folder's panel. One provider per view, so the claim is made once per view.
    const alpha = builtService();
    alpha.failure = new Error("No XAVET service executable could be found.");
    const provider = new PlanViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", builtService()),
    ]);

    await provider.refresh();

    assert.deepEqual(
      provider.models.map((each) => each.state),
      ["service-unavailable", "built"],
    );
  });

  it("tells its listeners once per refresh, and stops when they unsubscribe", async () => {
    const provider = new PlanViewProvider([workspace(ROOT, builtService())]);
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
});
