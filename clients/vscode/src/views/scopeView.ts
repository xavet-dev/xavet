/**
 * The scope view (M2Db-2, Task 7) -- what the imported profile puts in scope.
 *
 * One read-only method, `scope.show`. `scope_service.get_scope_view` reads the workspace's profile
 * through the shared reader, calls the frozen M2a resolver, and returns what the resolver returned:
 * `profile_id` plus `scope`, carrying `scope_resolver.resolve_scope`'s output **unmodified** under
 * its own four key names. The service adds no key, drops none and renames none -- and neither does
 * this view.
 *
 * **Navigable, not summarized.** Two of the resolver's four keys are containers whose *contents* are
 * the answer: `per_layer_operations` is `{layer: [operation, …]}`, and `applicable_gates` is a list
 * of four-key records carrying `criteria_links` and `operations_in_scope`. A view that rendered
 * either as a count would be hiding the only thing in it worth reading, so the tree walks all the
 * way down -- which `model.ts`'s recursion gives for free.
 *
 * **The resolver's key order is a contract; a mapping's is not.** `scope_service.SCOPE_KEYS` states
 * the four names in the resolver's own order, and `test_scope_service.py` pins the exact key set
 * rather than "some scope data is present" because an earlier draft shortened two of them. So this
 * view orders those four and renders every further key after them: the order is fixed, the set
 * stays derived.
 *
 * **Every failure is an issue, and there are no findings to show.** `get_scope_view` produces none:
 * `resolve_scope` is a pure function that is only ever reached with a profile the shared reader has
 * already validated, and everything before it -- `profile-not-imported`, `content-hash-mismatch`,
 * `profile-invalid`, `workspace-path-escape`, `workspace-not-found` -- arrives as a `Result.issue`.
 * A "findings" heading here would be inventing a service concept this method does not have, which
 * is row 12 of the plan's state table and the reason it is worded the way it is.
 *
 * **"No profile imported" reads the same here as in the intake view.** Deliberately: `get_scope_view`
 * loads its profile through `intake_service.load_profile` rather than through a second
 * `objects["sut_profile"]` lookup, so it reports the *same* `profile-not-imported` issue, and row 11
 * is one state seen in two views rather than two states that happen to look alike.
 *
 * Nothing here imports `vscode`; the provider is a plain node-producing shape and `extension.ts`
 * adapts it to a `TreeDataProvider`.
 */

import { Issue } from "../activation/detect";
import { PROFILE_NOT_IMPORTED_CODE } from "./intakeView";
import {
  MethodOutcome,
  MethodViewProvider,
  NO_WORKSPACE_DESCRIPTION,
  NO_WORKSPACE_LABEL,
  Readings,
  ViewNode,
  ViewWorkspace,
  answered,
  codesOf,
  dataField,
  firstMessage,
  groupNode,
  isMapping,
  noticeNode,
  orderedChildren,
  outcomeIssues,
  outcomeNodes,
  reading,
  replaceNode,
  stringField,
  unadvertisedHeadline,
  unreachableHeadline,
} from "./model";

/** The `contributes.views.xavet` entry this provider is registered for. */
export const SCOPE_VIEW_ID = "xavet.scope";

/** The one read-only method this view projects. */
export const SCOPE_SHOW_METHOD = "scope.show";

/** `scope.show`'s two keys, in the order `docs/assessor-workbench-cli.md` section 4.2 states them. */
export const SCOPE_SHOW_KEYS: readonly string[] = Object.freeze(["profile_id", "scope"]);

/**
 * The resolver's four keys, in the order and under the names `scope_service.SCOPE_KEYS` states.
 *
 * Named `SCOPE_RESOLVER_KEYS` rather than `SCOPE_KEYS` only so a reader of this file cannot confuse
 * it with {@link SCOPE_SHOW_KEYS} one line above; the vocabulary itself is the service's, verbatim.
 */
export const SCOPE_RESOLVER_KEYS: readonly string[] = Object.freeze([
  "layers_in_scope",
  "per_layer_operations",
  "applicable_criteria",
  "applicable_gates",
]);

/** Every method this view reaches, and the whole of what "read-only" means for it. */
export const SCOPE_VIEW_METHODS: readonly string[] = Object.freeze([SCOPE_SHOW_METHOD]);

/** The node a window with nothing open shows, named so a test can find it without matching prose. */
export const SCOPE_NO_WORKSPACE_NODE_ID = "xavet.scope/no-workspace";

/** Which of the plan's states this workspace is in, for this view. Exactly one, and always one. */
export type ScopeViewState =
  /** Row 3: the window holds no folder at all. */
  | "no-workspace"
  /** Rows 4 and 6: the service could not be resolved, started, or reached. */
  | "service-unavailable"
  /** The server did not advertise `scope.show`, so this client did not call it (rule 5). */
  | "unsupported"
  /** Row 11: no profile has been imported yet, so there is nothing to resolve scope from. */
  | "no-profile"
  /** Row 12: a profile is on record and scope could not be resolved from it. */
  | "unresolved"
  /** Scope was resolved. */
  | "resolved";

/** One workspace's single reading -- the whole of this view's input, and pure data. */
export interface ScopeReadings {
  readonly root: string;
  readonly show: MethodOutcome;
}

/** What one workspace looks like: the state, the tree, and the few values a caller acts on. */
export interface ScopeViewModel {
  readonly state: ScopeViewState;
  /** The resolved root, or `null` when there is no workspace at all. */
  readonly root: string | null;
  readonly nodes: readonly ViewNode[];
  /** Every issue the reading carried. Never dropped, whatever the state. */
  readonly issues: readonly Issue[];
  /** The profile scope was resolved from, as the service stated it, or `""`. */
  readonly profileId: string;
  /** `layers_in_scope`, verbatim. Nothing here filters, sorts or counts what the resolver returned. */
  readonly layersInScope: readonly string[];
  /** Each applicable gate's `gate_id`, in the resolver's order. A convenience, never a derivation. */
  readonly gateIds: readonly string[];
}

/** One key of the resolver's `scope` tree, or `undefined`. */
function scopeField(outcome: MethodOutcome, key: string): unknown {
  const scope: unknown = dataField(outcome, "scope");
  return isMapping(scope) ? scope[key] : undefined;
}

/**
 * Which state one workspace is in.
 *
 * `no-profile` before `unresolved` for the same reason the intake view orders them that way: an
 * empty workspace and a corrupted one are different things to be told, and the service distinguishes
 * them with its own code rather than leaving it to be guessed.
 */
function decideState(readings: ScopeReadings): ScopeViewState {
  if (readings.show.kind === "failed") {
    return "service-unavailable";
  }
  if (readings.show.kind === "unsupported") {
    return "unsupported";
  }
  const result = answered(readings.show);
  if (result !== null && !result.ok) {
    return result.issues.some((issue) => issue.code === PROFILE_NOT_IMPORTED_CODE)
      ? "no-profile"
      : "unresolved";
  }
  return "resolved";
}

/** The sentence and the label for one state. Written once, so the tree and the model agree. */
function headline(state: ScopeViewState, readings: ScopeReadings | null): ViewNode {
  const id = readings === null ? SCOPE_NO_WORKSPACE_NODE_ID : `${readings.root}/state`;
  switch (state) {
    case "no-workspace":
      return noticeNode(id, NO_WORKSPACE_LABEL, NO_WORKSPACE_DESCRIPTION);
    case "service-unavailable":
      return unreachableHeadline(
        id,
        "The XAVET service could not be resolved, started, or reached, so nothing about this " +
          "workspace's scope can be shown. The workspace itself has not been judged.",
        outcomes(readings),
      );
    case "unsupported":
      return unadvertisedHeadline(
        id,
        `The service did not advertise ${SCOPE_SHOW_METHOD}, so this view did not call it.`,
        outcomes(readings),
      );
    case "no-profile":
      return noticeNode(
        id,
        "No profile imported",
        firstMessage(readings?.show ?? null),
        "Scope is resolved from the SUT profile on record, and this workspace tracks none yet. " +
          "That is an ordinary lifecycle state, not a problem.",
      );
    case "unresolved":
      return noticeNode(
        id,
        "Scope unresolved",
        codesOf(readings?.show ?? null).join(", "),
        "A profile is on record and scope could not be resolved from it. Every reason is an " +
          "issue, listed below: this method produces no findings.",
      );
    case "resolved":
      return noticeNode(id, "Scope resolved", summary(readings));
  }
}

/** How much is in scope, in the resolver's own counts -- read off its lists, never recomputed. */
function summary(readings: ScopeReadings | null): string {
  if (readings === null) {
    return "";
  }
  const layers = listOf(readings.show, "layers_in_scope").length;
  const criteria = listOf(readings.show, "applicable_criteria").length;
  const gates = listOf(readings.show, "applicable_gates").length;
  return (
    `${String(layers)} layer${layers === 1 ? "" : "s"}, ` +
    `${String(criteria)} criteri${criteria === 1 ? "on" : "a"}, ` +
    `${String(gates)} gate${gates === 1 ? "" : "s"}`
  );
}

/** One of the resolver's list-valued keys, or `[]` when the reading carried no scope. */
function listOf(outcome: MethodOutcome, key: string): readonly unknown[] {
  const value: unknown = scopeField(outcome, key);
  return Array.isArray(value) ? value : [];
}

/** The one outcome this view reads, as the list the shared headlines take. */
function outcomes(readings: ScopeReadings | null): readonly MethodOutcome[] {
  return readings === null ? [] : [readings.show];
}

/**
 * `scope.show`'s nodes, with the resolver's four keys in their stated order.
 *
 * `outcomeNodes` already orders the *top* level and appends the issues; all that is left is the one
 * level below, where `scope`'s children arrive in whatever order the mapping was serialized in.
 * Reordering the built children rather than rebuilding the subtree keeps the recursion, the ids and
 * the issue handling in exactly one place -- `model.ts` -- which is where the next view will find
 * them too.
 */
function scopeNodes(idPrefix: string, outcome: MethodOutcome): readonly ViewNode[] {
  return replaceNode(outcomeNodes(idPrefix, outcome, SCOPE_SHOW_KEYS), `${idPrefix}/scope`, (node) => ({
    ...node,
    children: orderedChildren(node.children, SCOPE_RESOLVER_KEYS),
  }));
}

/** One workspace's model, from an already-captured reading. Pure: no service, no editor, no clock. */
export function scopeViewModel(readings: ScopeReadings | null): ScopeViewModel {
  if (readings === null) {
    return {
      state: "no-workspace",
      root: null,
      nodes: [headline("no-workspace", null)],
      issues: [],
      profileId: "",
      layersInScope: [],
      gateIds: [],
    };
  }

  const state = decideState(readings);
  return {
    state,
    root: readings.root,
    nodes: [
      headline(state, readings),
      groupNode(
        `${readings.root}/${SCOPE_SHOW_METHOD}`,
        SCOPE_SHOW_METHOD,
        scopeNodes(`${readings.root}/${SCOPE_SHOW_METHOD}`, readings.show),
      ),
    ],
    issues: outcomeIssues(readings.show),
    profileId: stringField(readings.show, "profile_id"),
    layersInScope: listOf(readings.show, "layers_in_scope").map((layer) => String(layer)),
    gateIds: listOf(readings.show, "applicable_gates").map((gate) =>
      isMapping(gate) ? String(gate["gate_id"]) : String(gate),
    ),
  };
}

/**
 * The scope view, as a plain node-producing object.
 *
 * The reading, the multi-root grouping, the partial refresh and the listener set are `model.ts`'s
 * {@link MethodViewProvider}; what is left here is which method this view asks for and what it
 * makes of the answer.
 */
export class ScopeViewProvider extends MethodViewProvider<ScopeViewModel> {
  constructor(workspaces: readonly ViewWorkspace[]) {
    super(workspaces, SCOPE_VIEW_METHODS);
  }

  protected build(root: string, readings: Readings): ScopeViewModel {
    return scopeViewModel({ root, show: reading(readings, SCOPE_SHOW_METHOD) });
  }

  protected emptyNodes(): readonly ViewNode[] {
    return [headline("no-workspace", null)];
  }
}
