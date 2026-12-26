/**
 * Walking a built view tree, for the suites that assert what is in one.
 *
 * `views/model.ts` builds trees; nothing that ships ever searches one, because a `TreeDataProvider`
 * hands VS Code the roots and the editor asks for children as it expands them. Only tests need to
 * reach a node by id or to see the whole tree at once, which is why these two live here rather than
 * beside the builders -- the same rule `protocol-harness.ts` and `protocol-methods.ts` follow, and
 * the reason `src/test/support/` exists.
 */

import * as assert from "node:assert/strict";

import { ViewNode } from "../../views/model";

/** Every node of a tree, depth-first -- the whole of what a view is showing. */
export function flatten(nodes: readonly ViewNode[]): ViewNode[] {
  return nodes.flatMap((node) => [node, ...flatten(node.children)]);
}

/**
 * The node with `id` anywhere in a tree, or `undefined`.
 *
 * A `find` rather than a filter, deliberately: `ViewNode.id` becomes `TreeItem.id`, which is the
 * editor's key for the assessor's expansion state, so a duplicate id shadows rather than announcing
 * itself. `model.test.ts` pins uniqueness separately, and this helper is why it has to.
 */
export function nodeById(nodes: readonly ViewNode[], id: string): ViewNode | undefined {
  return flatten(nodes).find((node) => node.id === id);
}

/** Every label in a tree, depth-first, so a test can ask "is this key rendered at all?". */
export function labels(nodes: readonly ViewNode[]): string[] {
  return flatten(nodes).map((node) => node.label);
}

/**
 * The one node in `nodes` labelled `label`, insisting there is exactly one.
 *
 * The insistence is the point: the suites reach for a method's group by its label, and a
 * second node with the same label would make `[0]` a coin toss that happened to land right.
 */
export function named(nodes: readonly ViewNode[], label: string): ViewNode {
  const found = nodes.filter((node) => node.label === label);
  assert.equal(
    found.length,
    1,
    `expected exactly one node labelled ${label}, found ${String(found.length)}`,
  );
  return found[0] as ViewNode;
}
