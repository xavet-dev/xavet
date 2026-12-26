/**
 * The plan view (M2Db-2, Task 8) -- the built bundle, and everything wrong with it.
 *
 * One read-only method, `plan.show`. `plan_service.get_plan_review_view` is a pure read on the
 * service side -- "takes no lock, writes nothing, not even the transient lock file" -- and its
 * `data` is four keys: the workspace's `status`, the `profile_id`/`reference_id` the bundle is bound
 * to, and `artifacts`.
 *
 * **`artifacts` is a mapping keyed by artifact name.** `plan_service.get_plan_review_view` builds
 * `{name: {"object", "path", "content_hash", "content"} for name in GENERATED_ARTIFACT_NAMES}`.
 * `docs/assessor-workbench-cli.md` §4.2 states the same shape; this view is written against the
 * measured shape, and renders the mapping as what it is. A view that read it positionally would
 * show `[0]`, `[1]`, … and leave the assessor to know the order in order to know what they were
 * reading.
 *
 * **The name set is derived, never pinned.** Six names ship today. The view renders **every** key
 * the response's `artifacts` carries, so a seventh generated artifact appears the day the service
 * starts sending one instead of silently vanishing -- the same rule `model.ts` applies to a
 * `Result`'s top level, and the same reason.
 *
 * **The content is expanded, not summarized.** The service carries the documents themselves because
 * "an assessor cannot confirm what they cannot read", and `model.ts`'s recursion renders them for
 * free. Task 9 opens the same trees as read-only documents through a stable serializer; this view is
 * where they are first visible.
 *
 * **Every `content_hash` is the service's, displayed and never computed.** `storage.content_digest`
 * is the digest of record, and `get_plan_review_view` re-derives the three projections and compares
 * them itself -- that comparison is the service's, and reproducing it here would be a second
 * implementation of an integrity check disagreeing with the first. So this module hashes nothing.
 *
 * **`plan-not-built` is a lifecycle state, not a failure.** `_inspect_plan` raises it before it
 * reads anything, so the reading is a failed `Result` carrying **no data**. A brand-new workspace is
 * in that state, and rendering it as an error would say the workspace is broken when it is merely
 * new. "The bundle is on record and could not be read" (`content-hash-mismatch`,
 * `workspace-path-escape`) is a different thing to be told, so it is a different state -- the
 * precedent Task 7 recorded for `profile-not-imported` against `profile-invalid`.
 *
 * **Issues render alongside `data`, never instead of it.** `Result.ok` is *derived from* `issues`
 * (`errors.py`), so a complete bundle carrying one `projection-mismatch` arrives as `ok: false`
 * **with data**. `get_plan_review_view` says why in as many words: "a review view whose whole
 * purpose is to show what is wrong would be useless if finding something wrong emptied it".
 *
 * **Nothing here confirms and nothing here freezes.** The two mutating counterparts M2Dc adds are
 * not in protocol v1.0, and read-only means *unreachable* rather than merely unused: no node this
 * module builds carries a command, and the only method name that appears anywhere in this file is
 * `plan.show`. `src/test/support/protocol-methods.ts` holds the list this is checked against --
 * naming either of them here, even in a sentence saying they are absent, would be the one way to
 * break that check.
 *
 * Nothing here imports `vscode`; the provider is a plain node-producing shape and `extension.ts`
 * adapts it to a `TreeDataProvider`.
 */

import { Issue } from "../activation/detect";
import { artifactUri } from "./artifactUri";
import {
  MethodOutcome,
  MethodViewProvider,
  NO_WORKSPACE_DESCRIPTION,
  NO_WORKSPACE_LABEL,
  Readings,
  ViewNode,
  ViewWorkspace,
  codesOf,
  firstMessage,
  groupNode,
  isMapping,
  noticeNode,
  outcomeData,
  outcomeIssues,
  outcomeNodes,
  reading,
  replaceNode,
  stringField,
  unadvertisedHeadline,
  unreachableHeadline,
} from "./model";

/** The `contributes.views.xavet` entry this provider is registered for. */
export const PLAN_VIEW_ID = "xavet.plan";

/** The one read-only method this view projects. */
export const PLAN_SHOW_METHOD = "plan.show";

/**
 * `plan.show`'s four keys, in the order `get_plan_review_view` builds them.
 *
 * As everywhere in this plan, the list fixes the **order** and never the **set**: a key the service
 * adds that nothing here names is still rendered, after these four.
 */
export const PLAN_SHOW_KEYS: readonly string[] = Object.freeze([
  "status",
  "profile_id",
  "reference_id",
  "artifacts",
]);

/** Every method this view reaches, and the whole of what "read-only" means for it. */
export const PLAN_VIEW_METHODS: readonly string[] = Object.freeze([PLAN_SHOW_METHOD]);

/** The issue code that means "this workspace is new", rather than "this workspace is broken". */
export const PLAN_NOT_BUILT_CODE = "plan-not-built";

/** The status `review_plan` commits (`REVIEWED_STATUS`). Read, never inferred from a record. */
export const REVIEWED_STATUS = "reviewed";

/** The status `freeze_plan` commits (`workspace.FROZEN_STATUS`). */
export const FROZEN_STATUS = "frozen";

/** The node a window with nothing open shows, named so a test can find it without matching prose. */
export const PLAN_NO_WORKSPACE_NODE_ID = "xavet.plan/no-workspace";

/** Which of the plan's states this workspace is in, for this view. Exactly one, and always one. */
export type PlanViewState =
  /** Row 3: the window holds no folder at all. */
  | "no-workspace"
  /** Rows 4 and 6: the service could not be resolved, started, or reached. */
  | "service-unavailable"
  /** The server did not advertise `plan.show`, so this client did not call it (rule 5). */
  | "unsupported"
  /** Row 13: no plan has been built yet -- a lifecycle state, not a failure. */
  | "not-built"
  /** A bundle is on record and could not be read: `content-hash-mismatch`, `workspace-path-escape`. */
  | "unreadable"
  /** Row 8's shape, for this method: the bundle is there and the review found something. */
  | "issues"
  /** Row 14: built, and not yet reviewed. */
  | "built"
  /** Row 14's other half: `review_plan` has recorded a matching confirmation. */
  | "reviewed"
  /** Past reviewed: `freeze_plan` has published the bundle. */
  | "frozen";

/**
 * One entry of `artifacts`, as the service stated it.
 *
 * `name` is the mapping key; `object` is the same name repeated inside the entry, which the service
 * carries deliberately (one name per artifact: the tracked-object name *is* the file's base name)
 * and this client repeats rather than deduplicating -- a client that dropped one of the two would be
 * deciding which of the service's statements is redundant.
 */
export interface PlanArtifact {
  /** The key in the `artifacts` mapping. */
  readonly name: string;
  /** The tracked-object name the entry states. */
  readonly object: string;
  /** The workspace-relative path, verbatim. */
  readonly path: string;
  /** The service's digest, verbatim. **Never** recomputed from `content`. */
  readonly contentHash: string;
  /** The parsed document the service carried. Task 9 renders it; nothing here interprets it. */
  readonly content: unknown;
}

/** One workspace's single reading -- the whole of this view's input, and pure data. */
export interface PlanReadings {
  readonly root: string;
  readonly show: MethodOutcome;
}

/** What one workspace looks like: the state, the tree, and the few values a caller acts on. */
export interface PlanViewModel {
  readonly state: PlanViewState;
  /** The resolved root, or `null` when there is no workspace at all. */
  readonly root: string | null;
  readonly nodes: readonly ViewNode[];
  /** Every issue the reading carried. Never dropped, whatever the state. */
  readonly issues: readonly Issue[];
  /** The workspace's lifecycle status as the service stated it, or `""`. */
  readonly status: string;
  /** The profile the bundle is bound to, or `""`. */
  readonly profileId: string;
  /** The reference material the bundle is bound to, or `""`. */
  readonly referenceId: string;
  /** Every artifact the response carried, in the order the service sent them. Derived, not fixed. */
  readonly artifacts: readonly PlanArtifact[];
}

/** One key of an artifact entry as a string, or `""` -- the entry states all three as strings. */
function entryField(entry: Record<string, unknown>, key: string): string {
  const value: unknown = entry[key];
  return typeof value === "string" ? value : "";
}

/**
 * Every artifact the response carried, in the order the service sent them.
 *
 * `Object.keys` of the mapping, not a list written here: the *set* is the service's, so a seventh
 * generated artifact appears rather than vanishing, and a response missing one is short rather than
 * carrying an invented placeholder.
 */
function collectArtifacts(outcome: MethodOutcome): readonly PlanArtifact[] {
  const mapping: unknown = outcomeData(outcome)?.["artifacts"];
  if (!isMapping(mapping)) {
    return [];
  }
  return Object.keys(mapping).map((name) => {
    const entry: unknown = mapping[name];
    const fields = isMapping(entry) ? entry : {};
    return {
      name,
      object: entryField(fields, "object"),
      path: entryField(fields, "path"),
      // Read, never derived: `storage.content_digest` computed it on the service side, and this
      // client only ever repeats it.
      contentHash: entryField(fields, "content_hash"),
      content: fields["content"],
    };
  });
}

/**
 * Which state one workspace is in.
 *
 * The order is the priority: what the machine could not do outranks what the workspace contains;
 * "there is no bundle" outranks "the bundle is wrong", because the service reports the first with
 * its own code and an empty workspace and a corrupted one are different things to be told; and a
 * problem found in a bundle that *is* there outranks its lifecycle, because a stale projection is
 * what the assessor must read before deciding anything about a review. The lifecycle itself is
 * never lost: `status` is on the model and in the tree in every one of these states.
 */
function decideState(readings: PlanReadings): PlanViewState {
  if (readings.show.kind === "failed") {
    return "service-unavailable";
  }
  if (readings.show.kind === "unsupported") {
    return "unsupported";
  }
  const issues = outcomeIssues(readings.show);
  if (outcomeData(readings.show) === null) {
    return issues.some((each) => each.code === PLAN_NOT_BUILT_CODE) ? "not-built" : "unreadable";
  }
  if (issues.length > 0) {
    return "issues";
  }
  switch (stringField(readings.show, "status")) {
    case FROZEN_STATUS:
      return "frozen";
    case REVIEWED_STATUS:
      return "reviewed";
    default:
      // `build_plan` re-applies `plan-generated` on **every** build including a rebuild, so this is
      // that -- and any status a future service states that this client has never heard of, which
      // is still "there is a bundle and nobody has confirmed it here".
      return "built";
  }
}

/** The sentence and the label for one state. Written once, so the tree and the model agree. */
function headline(state: PlanViewState, readings: PlanReadings | null): ViewNode {
  const id = readings === null ? PLAN_NO_WORKSPACE_NODE_ID : `${readings.root}/state`;
  switch (state) {
    case "no-workspace":
      return noticeNode(id, NO_WORKSPACE_LABEL, NO_WORKSPACE_DESCRIPTION);
    case "service-unavailable":
      return unreachableHeadline(
        id,
        "The XAVET service could not be resolved, started, or reached, so nothing about this " +
          "workspace's plan can be shown. The workspace itself has not been judged.",
        outcomes(readings),
      );
    case "unsupported":
      return unadvertisedHeadline(
        id,
        `The service did not advertise ${PLAN_SHOW_METHOD}, so this view did not call it.`,
        outcomes(readings),
      );
    case "not-built":
      return noticeNode(
        id,
        "No plan built",
        firstMessage(readings?.show ?? null),
        "This workspace has no assessment plan yet. That is an ordinary lifecycle state, not a " +
          "problem: building one is a mutating operation and belongs to the CLI in M2Db.",
      );
    case "unreadable":
      return noticeNode(
        id,
        "Plan unreadable",
        codesOf(readings?.show ?? null).join(", "),
        "A bundle is on record and the service could not read it. The issues are listed below.",
      );
    case "issues":
      return noticeNode(
        id,
        "Plan has problems",
        codesOf(readings?.show ?? null).join(", "),
        "The bundle is on record and the review found something wrong with it. Everything the " +
          "service returned is still shown below, alongside the issues.",
      );
    case "built":
      return noticeNode(
        id,
        "Plan built, not reviewed",
        statusOf(readings),
        "The bundle has been built and no review has been recorded against it. Recording one is a " +
          "mutating operation and belongs to the CLI in M2Db.",
      );
    case "reviewed":
      return noticeNode(
        id,
        "Plan reviewed",
        statusOf(readings),
        "A review has been recorded against this bundle.",
      );
    case "frozen":
      return noticeNode(
        id,
        "Plan frozen",
        statusOf(readings),
        "The bundle has been published as a frozen plan of record.",
      );
  }
}

/** The workspace status the service stated, which is what a lifecycle headline says in one line. */
function statusOf(readings: PlanReadings | null): string {
  return readings === null ? "" : stringField(readings.show, "status");
}

/** The one outcome this view reads, as the list the shared headlines take. */
function outcomes(readings: PlanReadings | null): readonly MethodOutcome[] {
  return readings === null ? [] : [readings.show];
}

/**
 * The same nodes, with every artifact child carrying the URI that opens it (M2Db-2, Task 9).
 *
 * The tree is the way in. Task 9's read-only documents are addressed by
 * `xavet-artifact:/<name>.json?root=<root>`, and a document nothing links to is a feature only
 * somebody who read the source can use -- so the link is attached here, where the artifact keys are
 * already known, rather than reconstructed from a node id somewhere that would have to guess this
 * view's id scheme.
 *
 * Derived, never counted: whatever keys the `artifacts` *mapping* carried get a URI, so a seventh
 * generated artifact opens the day the service starts sending one. `replaceNode` swaps that one
 * node only, so the recursion, the ids and the issue handling all stay in `model.ts`.
 *
 * A mapping, and only a mapping. `plan_service.get_plan_review_view` builds `artifacts` keyed by
 * name, and `docs/assessor-workbench-cli.md` §4.2 states it as one; if it ever arrived as an array
 * the children would be labelled `[0]`, `[1]`… and every URI built from them would name an artifact
 * that cannot exist. The tree still shows the array -- it is what the service sent -- but nothing
 * offers to open a document that is not there.
 */
function openableArtifacts(
  nodes: readonly ViewNode[],
  root: string,
  showId: string,
  artifacts: unknown,
): ViewNode[] {
  if (!isMapping(artifacts)) {
    return [...nodes];
  }
  return replaceNode(nodes, `${showId}/artifacts`, (node) => ({
    ...node,
    children: node.children.map((child) => ({
      ...child,
      open: artifactUri({ root, name: child.label }),
    })),
  }));
}

/** One workspace's model, from an already-captured reading. Pure: no service, no editor, no clock. */
export function planViewModel(readings: PlanReadings | null): PlanViewModel {
  if (readings === null) {
    return {
      state: "no-workspace",
      root: null,
      nodes: [headline("no-workspace", null)],
      issues: [],
      status: "",
      profileId: "",
      referenceId: "",
      artifacts: [],
    };
  }

  const state = decideState(readings);
  const showId = `${readings.root}/${PLAN_SHOW_METHOD}`;
  return {
    state,
    root: readings.root,
    nodes: [
      headline(state, readings),
      groupNode(
        showId,
        PLAN_SHOW_METHOD,
        openableArtifacts(
          outcomeNodes(showId, readings.show, PLAN_SHOW_KEYS),
          readings.root,
          showId,
          outcomeData(readings.show)?.["artifacts"],
        ),
      ),
    ],
    issues: outcomeIssues(readings.show),
    status: stringField(readings.show, "status"),
    profileId: stringField(readings.show, "profile_id"),
    referenceId: stringField(readings.show, "reference_id"),
    artifacts: collectArtifacts(readings.show),
  };
}

/**
 * The plan view, as a plain node-producing object.
 *
 * The reading, the multi-root grouping, the partial refresh and the listener set are `model.ts`'s
 * {@link MethodViewProvider}; what is left here is which method this view asks for and what it
 * makes of the answer.
 */
export class PlanViewProvider extends MethodViewProvider<PlanViewModel> {
  constructor(workspaces: readonly ViewWorkspace[]) {
    super(workspaces, PLAN_VIEW_METHODS);
  }

  protected build(root: string, readings: Readings): PlanViewModel {
    return planViewModel({ root, show: reading(readings, PLAN_SHOW_METHOD) });
  }

  protected emptyNodes(): readonly ViewNode[] {
    return [headline("no-workspace", null)];
  }
}
