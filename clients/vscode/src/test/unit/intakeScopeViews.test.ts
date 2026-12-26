/**
 * The intake and scope views (M2Db-2, Task 7).
 *
 * Two more projections of two more read-only methods, and the first pair where the *same* lifecycle
 * state -- "no profile has been imported yet" -- has to read the same way in two different views.
 * Five properties are asserted here, and every one of them is a property of a pure mapping that
 * needs no editor:
 *
 * * **`intake.show`'s five keys and `scope.show`'s two render as the service named them**, in the
 *   order `docs/assessor-workbench-cli.md` section 4.2 states, with every further key the response
 *   carries rendered after them. Same rule as Task 6: the known list fixes the *order*, never the
 *   *set*.
 * * **`scope.show`'s four resolver keys are navigable**, not a blob. `per_layer_operations` is a
 *   mapping of layer to operations and `applicable_gates` is a list of four-key records, so the
 *   assessor has to be able to walk into a gate and read its `criteria_links` and
 *   `operations_in_scope` -- which is what "navigable" means here and what a flattened summary
 *   would destroy.
 * * **A failed `scope.show` renders its issues, and as issues.** `scope_service.get_scope_view`
 *   produces **no findings at all** -- `scope_resolver.resolve_scope` is a pure resolver and every
 *   failure on the way to it is a `Result.issue` (`profile-not-imported`, `content-hash-mismatch`,
 *   `profile-invalid`). A view offering a "findings" heading would be inventing a service concept.
 * * **"No profile imported" is its own state, in both views.** Row 11 of the plan's state table.
 *   Both methods answer it identically -- `ok: false`, `data: null`, one `profile-not-imported`
 *   issue -- and an ordinary lifecycle state rendered as a failure would tell the assessor their
 *   workspace is broken when it is merely new.
 * * **The `content_hash` shown is the service's.** Never recomputed, never re-derived from the
 *   `profile` tree beside it. A second digest implementation in a thin client is exactly what is
 *   kept out, and it is asserted twice: against a fixture whose hash deliberately does
 *   *not* match its own content, and as a source scan for any hashing at all.
 *
 * **The fixtures are captured protocol responses**, measured on 2026-08-22 by driving
 * `intake_service.get_profile_view` and `scope_service.get_scope_view` against a workspace built
 * from `tools/assessment/fixtures/sut-profiles/incomplete-profile.yaml` -- not hand-written, and not
 * a live service. The `profile` tree is abridged to the keys these
 * assertions read; every other shape below is the service's own, verbatim.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { Issue, ServiceResultJson } from "../../activation/detect";
import { JsonObject } from "../../protocol/framing";
import {
  INTAKE_SHOW_KEYS,
  INTAKE_VIEW_ID,
  INTAKE_VIEW_METHODS,
  IntakeViewModel,
  IntakeViewProvider,
  intakeViewModel,
} from "../../views/intakeView";
import {
  SCOPE_RESOLVER_KEYS,
  SCOPE_SHOW_KEYS,
  SCOPE_VIEW_ID,
  SCOPE_VIEW_METHODS,
  ScopeViewModel,
  ScopeViewProvider,
  scopeViewModel,
} from "../../views/scopeView";
import { moduleSpecifiers, vsCodeImports, withoutComments } from "../support/module-specifiers";
import { packageManifest } from "../support/extension-host";
import { packageRoot } from "../support/package-tree";
import { M2DC_MUTATING_METHODS, V1_READ_ONLY_METHODS } from "../support/protocol-methods";
import { FakeService, failed, issue, ok, workspace } from "../support/view-fixtures";
import { flatten, labels, nodeById } from "../support/view-nodes";

/** The root every fixture describes -- absolute and already resolved, as protocol §3.2 requires. */
const ROOT = "/srv/assessments/epb-alpha";

/** The digest the captured service response carried, prefix included. Never recomputed here. */
const CONTENT_HASH =
  "sha256:c9f3d876baea3ae1c05d4459c6b6f3cd97a194c77423fe054b6e29bb306a81e0";

/**
 * The `profile-not-imported` issue, verbatim from `intake_service`.
 *
 * The *same* issue answers both methods -- `scope_service.get_scope_view` reads its profile through
 * `intake_service.load_profile` rather than through a second `objects["sut_profile"]` lookup -- which
 * is why row 11 of the state table is one state read in two views rather than two states.
 */
function notImported(): Issue {
  return issue(
    "profile-not-imported",
    "this workspace tracks no SUT profile yet; import one with " +
      "`xavet intake import-profile` before resolving scope or building a plan",
    "objects.sut_profile",
  );
}

/** `intake.show`'s `data`: `_profile_view`'s five keys (`intake_service.py`). */
function profileView(overrides: Record<string, unknown> = {}): JsonObject {
  return {
    profile_id: "fixture-incomplete-profile",
    object: "sut_profile",
    path: "intake/sut_profile-c9f3d876baea3ae1c05d4459c6b6f3cd97a194c77423fe054b6e29bb306a81e0.json",
    content_hash: CONTENT_HASH,
    profile: {
      profile_id: "fixture-incomplete-profile",
      layers: [
        {
          layer: "architecture",
          operations: [
            { operation: "generate", applicable: true, mandatory: false },
            { operation: "edit", applicable: true, mandatory: false },
          ],
        },
      ],
      authority_map: [
        {
          authority_level: "A3",
          layer: "architecture",
          operation: "generate",
          use_case_ref: "uc-incomplete",
        },
      ],
    },
    ...overrides,
  } as JsonObject;
}

/** `scope.show`'s `data`: `profile_id` plus the resolver's four keys, unmodified. */
function scopeView(overrides: Record<string, unknown> = {}): JsonObject {
  return {
    profile_id: "fixture-incomplete-profile",
    scope: {
      layers_in_scope: ["architecture"],
      per_layer_operations: { architecture: ["edit", "generate", "validate"] },
      applicable_criteria: ["D0.1", "D0.2", "D0.3", "D1.2", "D1.4"],
      applicable_gates: [
        {
          gate_id: "G1",
          criteria_links: ["D0.1", "D0.2"],
          scope_basis: "applicable",
          operations_in_scope: [
            { layer: "architecture", operation: "generate", use_case_refs: ["uc-incomplete"] },
            { layer: "architecture", operation: "edit", use_case_refs: [] },
          ],
        },
        {
          gate_id: "G2",
          criteria_links: ["D0.1", "D1.4", "D2.3"],
          scope_basis: "applicable",
          operations_in_scope: [
            { layer: "architecture", operation: "validate", use_case_refs: ["uc-incomplete"] },
          ],
        },
      ],
    },
    ...overrides,
  } as JsonObject;
}

/** One intake model from an already-captured response, which is the whole of that view's input. */
function intake(result: ServiceResultJson): IntakeViewModel {
  return intakeViewModel({
    root: ROOT,
    show: { kind: "answered", method: "intake.show", result },
  });
}

/** One scope model from an already-captured response. */
function scope(result: ServiceResultJson): ScopeViewModel {
  return scopeViewModel({
    root: ROOT,
    show: { kind: "answered", method: "scope.show", result },
  });
}

/** A service that answers both of this task's methods with the captured healthy fixtures. */
function healthyService(): FakeService {
  const service = new FakeService();
  service.answers.set("intake.show", ok(profileView()));
  service.answers.set("scope.show", ok(scopeView()));
  return service;
}

/** A service whose workspace has no profile yet -- the state both views have to agree about. */
function unimportedService(): FakeService {
  const service = new FakeService();
  service.answers.set("intake.show", failed(null, notImported()));
  service.answers.set("scope.show", failed(null, notImported()));
  return service;
}

interface Manifest {
  contributes?: { views?: Record<string, ReadonlyArray<{ id?: unknown; name?: unknown }>> };
}

function manifest(): Manifest {
  return packageManifest() as unknown as Manifest;
}

/** One view module's source, for the guards that are properties of the text rather than a call. */
function viewSource(name: string): string {
  return fs.readFileSync(path.join(packageRoot(), "src", "views", name), "utf8");
}

describe("the intake and scope contributions", () => {
  it("declares both entries under the XAVET container, beside the workspace view", () => {
    const container = manifest().contributes?.views?.["xavet"] ?? [];

    assert.deepEqual(
      container.map((each) => [each.id, each.name]),
      [
        ["xavet.workspace", "Workspace"],
        ["xavet.intake", "Intake"],
        ["xavet.scope", "Scope"],
        // Task 8's, listed here so this stays an exhaustive claim about the container rather than
        // a subset check that would stop noticing an entry nobody meant to add.
        ["xavet.plan", "Plan"],
      ],
    );
  });

  it("names only read-only methods, and never a mutating one", () => {
    for (const method of [...INTAKE_VIEW_METHODS, ...SCOPE_VIEW_METHODS]) {
      assert.ok(V1_READ_ONLY_METHODS.includes(method), `${method} is not a v1.0 method`);
      assert.ok(!M2DC_MUTATING_METHODS.includes(method), `${method} is a mutating method`);
    }
    assert.deepEqual([...INTAKE_VIEW_METHODS], ["intake.show"]);
    assert.deepEqual([...SCOPE_VIEW_METHODS], ["scope.show"]);
  });

  it("names no mutating method anywhere in either source", () => {
    for (const name of ["intakeView.ts", "scopeView.ts"]) {
      const source = viewSource(name);
      for (const method of M2DC_MUTATING_METHODS) {
        assert.ok(!source.includes(method), `${name} names the mutating method ${method}`);
      }
    }
  });

  it("keeps both view modules loadable in a tier where the editor API does not exist", () => {
    for (const name of ["intakeView.ts", "scopeView.ts"]) {
      assert.deepEqual(vsCodeImports(viewSource(name)), [], `${name} imports vscode`);
    }
  });

  it("registers both providers from extension.ts, so neither entry is an empty promise", () => {
    const source = withoutComments(fs.readFileSync(path.join(packageRoot(), "src", "extension.ts"), "utf8"));

    for (const symbol of [
      "IntakeViewProvider",
      "INTAKE_VIEW_ID",
      "ScopeViewProvider",
      "SCOPE_VIEW_ID",
    ]) {
      assert.match(source, new RegExp(`\\b${symbol}\\b`), `extension.ts never names ${symbol}`);
    }
    for (const id of [INTAKE_VIEW_ID, SCOPE_VIEW_ID]) {
      assert.ok(
        !source.includes(`"${id}"`),
        `extension.ts names the view id ${id} literally instead of importing it`,
      );
    }
  });
});

describe("mapping intake.show onto tree nodes", () => {
  it("renders all five keys, in the order the contract states them", () => {
    const view = intake(ok(profileView()));

    assert.deepEqual(
      view.nodes[1]?.children.map((node) => node.label),
      ["profile_id", "object", "path", "content_hash", "profile"],
    );
    assert.deepEqual([...INTAKE_SHOW_KEYS], [
      "profile_id",
      "object",
      "path",
      "content_hash",
      "profile",
    ]);
  });

  it("shows the tracked name, path and id beside their key rather than as children", () => {
    const view = intake(ok(profileView()));

    assert.equal(nodeById(view.nodes, `${ROOT}/intake.show/profile_id`)?.description, "fixture-incomplete-profile");
    assert.equal(nodeById(view.nodes, `${ROOT}/intake.show/object`)?.description, "sut_profile");
    assert.match(
      String(nodeById(view.nodes, `${ROOT}/intake.show/path`)?.description),
      /^intake\/sut_profile-/,
    );
  });

  it("expands the profile itself rather than summarizing it", () => {
    // The profile *is* the intake view's subject. A node showing "(a profile)" and nothing else
    // would make the assessor open the file the extension exists to save them from opening.
    const view = intake(ok(profileView()));

    const profile = nodeById(view.nodes, `${ROOT}/intake.show/profile`);
    assert.ok(profile !== undefined);
    assert.deepEqual(
      profile.children.map((child) => child.label),
      ["profile_id", "layers", "authority_map"],
    );
    const layer = nodeById(view.nodes, `${ROOT}/intake.show/profile/layers/0/layer`);
    assert.equal(layer?.description, "architecture");
  });

  it("renders every key the service sent, including one no list here names", () => {
    const view = intake(ok(profileView({ future_key: "a value M2Db-2 never heard of" })));

    assert.deepEqual(
      view.nodes[1]?.children.map((node) => node.label),
      ["profile_id", "object", "path", "content_hash", "profile", "future_key"],
    );
  });
});

describe("the content hash the intake view shows", () => {
  it("is the value the service sent, carried through as a field on the model", () => {
    const view = intake(ok(profileView()));

    assert.equal(view.contentHash, CONTENT_HASH);
    assert.equal(nodeById(view.nodes, `${ROOT}/intake.show/content_hash`)?.description, CONTENT_HASH);
  });

  it("is shown unchanged even when it does not match the profile beside it", () => {
    // The non-vacuous half. A view that recomputed the digest would "correct" this fixture and the
    // assertion above would pass either way; a thin client displays what the service stated and
    // leaves the integrity check where the integrity check lives.
    const wrong = "sha256:0000000000000000000000000000000000000000000000000000000000000000";

    const view = intake(ok(profileView({ content_hash: wrong })));

    assert.equal(view.contentHash, wrong);
    assert.equal(nodeById(view.nodes, `${ROOT}/intake.show/content_hash`)?.description, wrong);
  });

  it("is never computed: no view module imports a hashing primitive or calls one", () => {
    // `moduleSpecifiers` strips comments first, so this is about what the code *uses* rather than
    // about what the prose beside it explains -- which matters here, because explaining why there
    // is no digest in a thin client means naming the module there is no import of.
    for (const name of ["intakeView.ts", "scopeView.ts", "model.ts", "workspaceView.ts"]) {
      const source = viewSource(name);
      assert.deepEqual(
        moduleSpecifiers(source).filter((specifier) => /crypto|hash/i.test(specifier)),
        [],
        `${name} imports a hashing primitive`,
      );
      assert.ok(!/\bcreateHash\s*\(/.test(source), `${name} calls createHash`);
    }
  });
});

describe("mapping scope.show onto a navigable tree", () => {
  it("renders profile_id and scope, and the resolver's four keys under scope", () => {
    const view = scope(ok(scopeView()));

    assert.deepEqual(
      view.nodes[1]?.children.map((node) => node.label),
      ["profile_id", "scope"],
    );
    assert.deepEqual(
      nodeById(view.nodes, `${ROOT}/scope.show/scope`)?.children.map((node) => node.label),
      [...SCOPE_RESOLVER_KEYS],
    );
    assert.deepEqual([...SCOPE_SHOW_KEYS], ["profile_id", "scope"]);
  });

  it("orders the resolver's keys as scope_service states them, whatever order they arrive in", () => {
    // `SCOPE_KEYS` (`scope_service.py`) is a stated contract, and a mapping's key order is
    // not one -- the same reason `WORKSPACE_SHOW_KEYS` exists. The set is still derived: a fifth
    // resolver key would appear after these four rather than vanish.
    const reordered = {
      applicable_gates: [],
      per_layer_operations: {},
      applicable_criteria: [],
      layers_in_scope: [],
      future_resolver_key: "M2Db-2 never heard of this either",
    };

    const view = scope(ok({ profile_id: "p", scope: reordered } as unknown as JsonObject));

    assert.deepEqual(
      nodeById(view.nodes, `${ROOT}/scope.show/scope`)?.children.map((node) => node.label),
      [...SCOPE_RESOLVER_KEYS, "future_resolver_key"],
    );
  });

  it("walks into per_layer_operations one layer at a time", () => {
    const view = scope(ok(scopeView()));

    const perLayer = nodeById(view.nodes, `${ROOT}/scope.show/scope/per_layer_operations`);
    assert.ok(perLayer !== undefined);
    assert.deepEqual(
      perLayer.children.map((child) => child.label),
      ["architecture"],
    );
    assert.deepEqual(
      perLayer.children[0]?.children.map((child) => child.description),
      ["edit", "generate", "validate"],
    );
  });

  it("walks into a gate and reads its criteria links and operations in scope", () => {
    // The reason "navigable" is a checkbox: a gate is a four-key record, and a view that rendered
    // `applicable_gates` as a count would be hiding the only thing in it worth reading.
    const view = scope(ok(scopeView()));

    const gate = nodeById(view.nodes, `${ROOT}/scope.show/scope/applicable_gates/0`);
    assert.ok(gate !== undefined);
    assert.deepEqual(
      gate.children.map((child) => child.label),
      ["gate_id", "criteria_links", "scope_basis", "operations_in_scope"],
    );
    assert.equal(
      nodeById(view.nodes, `${ROOT}/scope.show/scope/applicable_gates/0/gate_id`)?.description,
      "G1",
    );
    assert.deepEqual(
      nodeById(view.nodes, `${ROOT}/scope.show/scope/applicable_gates/0/criteria_links`)?.children.map(
        (child) => child.description,
      ),
      ["D0.1", "D0.2"],
    );
    assert.equal(
      nodeById(
        view.nodes,
        `${ROOT}/scope.show/scope/applicable_gates/1/operations_in_scope/0/operation`,
      )?.description,
      "validate",
    );
  });

  it("lists every applicable criterion rather than a count of them", () => {
    const view = scope(ok(scopeView()));

    assert.deepEqual(
      nodeById(view.nodes, `${ROOT}/scope.show/scope/applicable_criteria`)?.children.map(
        (child) => child.description,
      ),
      ["D0.1", "D0.2", "D0.3", "D1.2", "D1.4"],
    );
  });

  it("carries the resolved layers and gate ids on the model, for a caller that asks", () => {
    const view = scope(ok(scopeView()));

    assert.deepEqual(view.layersInScope, ["architecture"]);
    assert.deepEqual(view.gateIds, ["G1", "G2"]);
    assert.equal(view.profileId, "fixture-incomplete-profile");
  });
});

describe("the states the intake and scope views distinguish", () => {
  it("says there is no workspace when the window holds none", () => {
    // Row 3, in both views.
    assert.equal(intakeViewModel(null).state, "no-workspace");
    assert.equal(scopeViewModel(null).state, "no-workspace");
    assert.equal(intakeViewModel(null).root, null);
    assert.match(String(scopeViewModel(null).nodes[0]?.description), /open/i);
  });

  it("reports no profile imported as its own state, identically in both views", () => {
    // Row 11. `profile-not-imported` is an ordinary lifecycle state -- a brand-new workspace has it
    // -- and a view that rendered it as a failure would say the workspace is broken when it is new.
    const intakeView = intake(failed(null, notImported()));
    const scopeState = scope(failed(null, notImported()));

    assert.equal(intakeView.state, "no-profile");
    assert.equal(scopeState.state, "no-profile");
    for (const view of [intakeView, scopeState]) {
      assert.equal(view.nodes[0]?.kind, "notice");
      assert.match(String(view.nodes[0]?.label), /profile/i);
      assert.deepEqual(
        view.issues.map((each) => each.code),
        ["profile-not-imported"],
        "the service's own issue was dropped on the way to the state",
      );
    }
  });

  it("reports the imported profile, and the resolved scope, as their own states", () => {
    assert.equal(intake(ok(profileView())).state, "imported");
    assert.equal(scope(ok(scopeView())).state, "resolved");
  });

  it("renders a failed scope.show as issues rather than as an empty scope", () => {
    // Row 12. Every one of these is a `Result.issue` on the service side; `get_scope_view` produces
    // no findings at all, because `resolve_scope` is only ever reached with a valid profile.
    for (const problem of [
      issue(
        "content-hash-mismatch",
        "tracked object intake/sut_profile-c9f3d8.json hashes to sha256:ab, but its path claims " +
          "sha256:c9f3d8; the file has been modified out of band or is corrupt",
        "sut_profile-c9f3d8.json",
      ),
      issue(
        "profile-invalid",
        "profile is not valid against sut-profile.schema.json: layers[0] is missing 'operations'",
        "objects.sut_profile",
      ),
    ]) {
      const view = scope(failed(null, problem));

      assert.equal(view.state, "unresolved", problem.code);
      assert.ok(labels(view.nodes).includes(problem.code), `${problem.code} was not rendered`);
      assert.deepEqual(view.issues, [problem]);
      assert.ok(
        flatten(view.nodes).some((node) => node.kind === "issue" && node.label === problem.code),
        `${problem.code} was rendered as something other than an issue`,
      );
    }
  });

  it("offers no findings heading, because the resolver produces no findings", () => {
    const view = scope(failed(null, issue("profile-invalid", "not schema-valid", "objects.sut_profile")));

    assert.ok(!labels(view.nodes).some((label) => /finding/i.test(label)));
    assert.ok(!flatten(view.nodes).some((node) => /finding/i.test(node.description)));
  });

  it("reports an unreadable profile in the intake view too, and not as a missing one", () => {
    const problem = issue("profile-invalid", "profile is not valid against sut-profile.schema.json", "objects.sut_profile");

    const view = intake(failed(null, problem));

    assert.equal(view.state, "unreadable");
    assert.deepEqual(view.issues, [problem]);
    assert.equal(view.contentHash, "");
  });

  it("reports a service that could not be reached as unavailable, not as a missing profile", () => {
    // Rows 4 and 6. An unresolvable executable and a dead process both arrive as a failed outcome,
    // and "no profile imported" would be a statement about the workspace this view cannot make.
    const message = "No XAVET service executable could be found.";
    for (const view of [
      intakeViewModel({ root: ROOT, show: { kind: "failed", method: "intake.show", message } }),
      scopeViewModel({ root: ROOT, show: { kind: "failed", method: "scope.show", message } }),
    ]) {
      assert.equal(view.state, "service-unavailable");
      assert.match(String(view.nodes[0]?.description), /No XAVET service executable/);
    }
  });

  it("reports a method the server never advertised without calling it", () => {
    const message = 'the service did not advertise "scope.show"';
    const view = scopeViewModel({
      root: ROOT,
      show: { kind: "unsupported", method: "scope.show", message },
    });

    assert.equal(view.state, "unsupported");
    assert.ok(labels(view.nodes).some((label) => label.includes("scope.show")));
  });

  it("gives every state a leading node so the tree itself says which one it is", () => {
    for (const views of [
      [
        intakeViewModel(null),
        intake(ok(profileView())),
        intake(failed(null, notImported())),
        intake(failed(null, issue("profile-invalid", "not schema-valid"))),
        intakeViewModel({ root: ROOT, show: { kind: "failed", method: "intake.show", message: "gone" } }),
      ],
      [
        scopeViewModel(null),
        scope(ok(scopeView())),
        scope(failed(null, notImported())),
        scope(failed(null, issue("content-hash-mismatch", "corrupt"))),
        scopeViewModel({ root: ROOT, show: { kind: "failed", method: "scope.show", message: "gone" } }),
      ],
    ]) {
      const seen = new Set<string>();
      for (const view of views) {
        const headline = view.nodes[0];
        assert.ok(headline !== undefined, view.state);
        assert.equal(headline.kind, "notice");
        assert.ok(!seen.has(headline.label), `two states share the headline ${headline.label}`);
        seen.add(headline.label);
      }
    }
  });
});

describe("the intake and scope view providers", () => {
  it("each reads its own single method, for every workspace the window holds", async () => {
    const alpha = healthyService();
    const beta = healthyService();
    const intakeProvider = new IntakeViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);
    const scopeProvider = new ScopeViewProvider([workspace("/ws/alpha", alpha)]);

    await intakeProvider.refresh();
    await scopeProvider.refresh();

    assert.deepEqual(alpha.calls, ["intake.show", "scope.show"]);
    assert.deepEqual(beta.calls, ["intake.show"]);
    assert.deepEqual(
      intakeProvider.models.map((each) => [each.root, each.state]),
      [
        ["/ws/alpha", "imported"],
        ["/ws/beta", "imported"],
      ],
    );
    assert.deepEqual(
      scopeProvider.models.map((each) => each.state),
      ["resolved"],
    );
  });

  it("never asks for anything but its own read-only method", async () => {
    // The claim the plan asks for, made against what the provider *did*, not only what it declares.
    const service = healthyService();
    const providers = [new IntakeViewProvider([workspace(ROOT, service)]), new ScopeViewProvider([workspace(ROOT, service)])];

    for (const provider of providers) {
      await provider.refresh();
    }

    // The exact list first: a `for` over `service.calls` is green on an empty `calls`, so two
    // providers that asked for nothing at all would have passed the loop below unchanged.
    assert.deepEqual(service.calls, [...INTAKE_VIEW_METHODS, ...SCOPE_VIEW_METHODS]);
    for (const method of service.calls) {
      assert.ok(!M2DC_MUTATING_METHODS.includes(method), `a provider called ${method}`);
      assert.ok(
        [...INTAKE_VIEW_METHODS, ...SCOPE_VIEW_METHODS].includes(method),
        `a provider called ${method}`,
      );
    }
  });

  it("shows the no-workspace state before anything has been read", () => {
    assert.equal(new IntakeViewProvider([]).getChildren()[0]?.kind, "notice");
    assert.equal(new ScopeViewProvider([]).getChildren()[0]?.kind, "notice");
    assert.equal(new IntakeViewProvider([]).getChildren().length, 1);
  });

  it("hands the tree out one level at a time, children by node", async () => {
    const provider = new ScopeViewProvider([workspace(ROOT, healthyService())]);
    await provider.refresh();

    const top = provider.getChildren();
    const method = top.find((node) => node.label === "scope.show");
    assert.ok(method !== undefined);
    assert.deepEqual(
      provider.getChildren(method).map((node) => node.label),
      ["profile_id", "scope"],
    );
  });

  it("groups a multi-root window so one workspace's missing profile is not the other's", async () => {
    const provider = new IntakeViewProvider([
      workspace("/ws/alpha", healthyService()),
      workspace("/ws/beta", unimportedService()),
    ]);

    await provider.refresh();

    assert.deepEqual(
      provider.getChildren().map((node) => node.label),
      ["/ws/alpha", "/ws/beta"],
    );
    assert.deepEqual(
      provider.models.map((each) => each.state),
      ["imported", "no-profile"],
    );
  });

  it("tells its listeners once per refresh, and stops when they unsubscribe", async () => {
    const provider = new ScopeViewProvider([workspace(ROOT, healthyService())]);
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
    const provider = new IntakeViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", beta),
    ]);

    // A full refresh first, which is the state a scoped Refresh actually arrives in. Without it
    // `previous` is empty, the "keep what was not re-read" branch never runs, and deleting that
    // branch -- which would collapse a multi-root tree to the one folder that was named -- keeps
    // the case green.
    await provider.refresh();
    assert.equal(provider.models.length, 2);
    alpha.calls.length = 0;
    beta.calls.length = 0;

    await provider.refresh(["/ws/beta"]);

    assert.deepEqual(alpha.calls, []);
    assert.deepEqual(beta.calls, ["intake.show"]);
    assert.deepEqual(
      provider.models.map((model) => model.root),
      ["/ws/alpha", "/ws/beta"],
      "a scoped refresh dropped the workspace it was not asked about",
    );
  });

  it("lets one workspace fail without taking the other's view down", async () => {
    // `MethodViewProvider` reads the window's folders sequentially, and each workspace owns a
    // separate service; a refresh that let one rejection escape would blank every other
    // folder's panel. One provider per view, so the claim is made once per view.
    const alpha = healthyService();
    alpha.failure = new Error("No XAVET service executable could be found.");
    const provider = new ScopeViewProvider([
      workspace("/ws/alpha", alpha),
      workspace("/ws/beta", healthyService()),
    ]);

    await provider.refresh();

    assert.deepEqual(
      provider.models.map((each) => each.state),
      ["service-unavailable", "resolved"],
    );
  });
});
