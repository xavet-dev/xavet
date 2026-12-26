/**
 * The shared view machinery in `views/model.ts`, on the branches the four view suites do not reach.
 *
 * Each view's own suite drives the model it builds, which leaves the *fallbacks* -- the branches
 * that exist because a service can surprise this client -- exercised by nothing. Deleting any one
 * of them used to keep the whole suite green while silently dropping a payload, reporting a
 * workspace as valid that was never read, or letting one view's adapter take a refresh down.
 *
 * Node-id uniqueness is here too, and it is not cosmetic: `ViewNode.id` becomes `TreeItem.id`, which
 * is the editor's key for the assessor's expansion state, and `nodeById` is a `find` -- a duplicate
 * shadows rather than announcing itself.
 */

import * as assert from "node:assert/strict";

import { WorkspaceService } from "../../activation/workbench";
import { JsonObject } from "../../protocol/framing";
import {
  MethodOutcome,
  ViewNode,
  describeScalar,
  groupNode,
  orderedChildren,
  reading,
  replaceNode,
  resultNodes,
} from "../../views/model";
import { WorkspaceViewProvider } from "../../views/workspaceView";
import { issue, result } from "../support/view-fixtures";
import { flatten, nodeById } from "../support/view-nodes";

describe("reading one method's outcome out of a set of readings", () => {
  it("hands back the outcome that is there", () => {
    const answered: MethodOutcome = {
      kind: "answered",
      method: "workspace.show",
      result: result(true, {}),
    };

    assert.equal(reading(new Map([["workspace.show", answered]]), "workspace.show"), answered);
  });

  it("answers a method nobody asked for with a failure rather than with undefined", () => {
    // The fallback nothing exercised. `build` is only ever called with a map populated from the
    // view's own `methods`, so this cannot fire today -- but it is the difference between a view
    // reporting "this was never asked" and a view crashing on `undefined.kind` the day a method is
    // added to a view's list and not to its `build`.
    const outcome = reading(new Map(), "scope.show");

    assert.equal(outcome.kind, "failed");
    assert.equal(outcome.method, "scope.show");
    assert.match(outcome.message, /never asked/);
  });
});

describe("turning one Result into nodes", () => {
  it("shows data the contract says is a mapping even when it arrives as something else", () => {
    // A view that hid what it did not expect is a view that cannot be debugged, and this branch is
    // reachable the moment a future service answers with a list.
    const nodes = resultNodes("/ws", result(true, [1, 2]), ["status"]);

    assert.deepEqual(
      nodes.map((node) => node.label),
      ["data"],
    );
    assert.equal(nodes[0]?.description, "(2 entries)");
    assert.deepEqual(
      nodes[0]?.children.map((child) => child.description),
      ["1", "2"],
    );
  });

  it("shows a scalar `data` rather than swallowing it", () => {
    assert.deepEqual(
      resultNodes("/ws", result(true, "a bare string"), []).map((node) => node.description),
      ["a bare string"],
    );
  });

  it("renders nothing for `data: null`, because an absent descriptor is not an empty one", () => {
    assert.deepEqual(resultNodes("/ws", result(false, null), []), []);
  });

  it("keeps the issues of a failed result that carried no data at all", () => {
    const nodes = resultNodes("/ws", result(false, null, [issue("plan-not-built")]), []);

    assert.deepEqual(
      nodes.map((node) => node.label),
      ["Issues (1)"],
    );
  });
});

describe("describing a scalar", () => {
  it("says what the service sent, without quoting a boolean into a string", () => {
    assert.deepEqual(
      [null, "text", 1, 1.5, true, false].map(describeScalar),
      ["null", "text", "1", "1.5", "true", "false"],
    );
  });
});

describe("ordering and replacing built nodes", () => {
  const children: readonly ViewNode[] = [
    groupNode("a/extra", "extra", []),
    groupNode("a/second", "second", []),
    groupNode("a/first", "first", []),
  ];

  it("puts the named keys first, in the order they were named", () => {
    assert.deepEqual(
      orderedChildren(children, ["first", "second"]).map((node) => node.label),
      ["first", "second", "extra"],
    );
  });

  it("keeps a key it was never told about rather than dropping it", () => {
    // The *set* stays derived: a fifth resolver key appears after the four the contract states,
    // instead of vanishing because nobody added it to a list here.
    assert.deepEqual(
      orderedChildren(children, ["first"]).map((node) => node.label),
      ["first", "extra", "second"],
    );
  });

  it("names no node it was told about that is not there", () => {
    assert.deepEqual(
      orderedChildren(children, ["absent", "first"]).map((node) => node.label),
      ["first", "extra", "second"],
    );
  });

  it("replaces exactly the one node whose id matches, and leaves the rest untouched", () => {
    const replaced = replaceNode(children, "a/second", (node) => ({ ...node, label: "renamed" }));

    assert.deepEqual(
      replaced.map((node) => node.label),
      ["extra", "renamed", "first"],
    );
    assert.equal(replaced[0], children[0], "an untouched node was rebuilt");
  });

  it("changes nothing when no node carries that id", () => {
    assert.deepEqual(replaceNode(children, "a/absent", (node) => node), [...children]);
  });
});

describe("the ids a tree hands the editor", () => {
  /** One workspace's service, answering both of the workspace view's methods. */
  class FakeService implements WorkspaceService {
    constructor(private readonly root: string) {}

    async start(): Promise<readonly string[]> {
      return ["workspace.show", "workspace.validate"];
    }

    supports(): boolean {
      return true;
    }

    async call(method: string): Promise<JsonObject> {
      const data =
        method === "workspace.show"
          ? { root: this.root, status: "draft", objects: { sut_profile: { path: "p" } } }
          : { workspace: this.root, frozen_bundle_present: false, repairs_available: [] };
      return result(true, data, [issue("some-code")]) as unknown as JsonObject;
    }

    async dispose(): Promise<void> {}
  }

  it("gives every node in a multi-root tree an id of its own", async () => {
    // `TreeItem.id` is the editor's key for the assessor's expansion state, and `nodeById` is a
    // `find`: a duplicate shadows silently rather than announcing itself, and VS Code rejects two
    // items sharing one id outright.
    const provider = new WorkspaceViewProvider([
      { root: "/ws/alpha", service: () => new FakeService("/ws/alpha") },
      { root: "/ws/beta", service: () => new FakeService("/ws/beta") },
    ]);

    await provider.refresh();
    const nodes = flatten([...provider.getChildren()]);

    assert.ok(nodes.length > 10, `only ${String(nodes.length)} nodes were built`);
    const ids = nodes.map((node) => node.id);
    assert.deepEqual(
      [...new Set(ids)].sort(),
      [...ids].sort(),
      `duplicate node ids: ${ids.filter((id, index) => ids.indexOf(id) !== index).join(", ")}`,
    );
    // And every id is findable, which is what makes the uniqueness claim about the tree the editor
    // actually walks rather than about a list built beside it.
    for (const node of nodes) {
      assert.equal(nodeById(provider.getChildren(), node.id)?.id, node.id);
    }
  });

  it("finishes a refresh even when one listener throws", async () => {
    // One view's adapter throwing is that adapter's problem: without the guard it rejected
    // `refresh()` and every listener after it was skipped, so one bad view took the others down.
    const provider = new WorkspaceViewProvider([
      { root: "/ws/alpha", service: () => new FakeService("/ws/alpha") },
    ]);
    let told = 0;
    provider.onDidChange(() => {
      throw new Error("this adapter is broken");
    });
    provider.onDidChange(() => {
      told += 1;
    });

    await provider.refresh();

    assert.equal(told, 1);
    assert.equal(provider.models.length, 1);
  });
});
