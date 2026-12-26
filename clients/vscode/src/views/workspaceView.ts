/**
 * The workspace view (M2Db-2, Task 6) -- the first thing the assessor actually looks at.
 *
 * It projects two read-only methods and nothing else: `workspace.show`, the workspace descriptor,
 * and `workspace.validate`, the diagnosis. Both are read-only on the service side by construction --
 * `validate_workspace` takes no lock and performs no write, ever -- and neither has a mutating
 * counterpart anywhere in protocol v1.0.
 *
 * **Why a `state` and not just a tree.** The plan's state table asks for rows 3, 7, 8, 9 and 10 to
 * be *distinguishable*, and "the tree looks different" is not a claim a test can make without
 * pinning pixels. So the model carries one discriminant, and the tree carries one headline node
 * derived from it: the assessor reads the sentence, and Task 12 walks the table.
 *
 * **Why `locked` outranks `issues`.** A lock holder is never an `Issue` on the service side -- another
 * process working is not a workspace problem -- so a view that only watched `issues` would never
 * mention it at all. And when both are present the lock is what the assessor must read first: a
 * held lock means an operation is in flight, so whatever validation reported may already be stale.
 * The issues are still rendered in full; only the headline changes.
 *
 * **Why a failed `workspace.show` is its own state.** `open_workspace` answers `ok: false` with
 * `data: null` for the five load failures it names, and that is a different
 * thing from "the workspace has problems": the folder could not be opened at all. Rendering it as an
 * empty descriptor would tell the assessor the workspace is empty when it is not a workspace.
 *
 * **Why a failed *service* is a third state again.** Rows 4 and 6 -- no executable, dead process,
 * handshake failure -- arrive as a failed outcome, and a view that showed them as "no data" would be
 * describing the workspace when the problem is the machine.
 *
 * Nothing here imports `vscode`; the provider is a plain node-producing shape and `extension.ts`
 * adapts it to a `TreeDataProvider`.
 */

import {
  Issue,
  ServiceResultJson,
  WORKSPACE_SHOW_METHOD,
  WORKSPACE_VALIDATE_METHOD,
  classifyWorkspaceShow,
} from "../activation/detect";
import {
  MethodOutcome,
  MethodViewProvider,
  NO_WORKSPACE_DESCRIPTION,
  NO_WORKSPACE_LABEL,
  Readings,
  ViewNode,
  ViewWorkspace,
  answered,
  dataField,
  groupNode,
  issueCodes,
  noticeNode,
  outcomeIssues,
  outcomeNodes,
  reading,
  stringField,
  unadvertisedHeadline,
  unreachableHeadline,
} from "./model";

/** The `contributes.views.xavet` entry this provider is registered for. */
export const WORKSPACE_VIEW_ID = "xavet.workspace";

/** The workspace descriptor's keys, in the order `docs/assessor-workbench-cli.md` section 4.2 states them. */
export const WORKSPACE_SHOW_KEYS: readonly string[] = Object.freeze([
  "root",
  "workspace_version",
  "status",
  "objects",
  "last_operation",
]);

/** `workspace.validate`'s four keys, in the order section 4.2 states them. */
export const WORKSPACE_VALIDATE_KEYS: readonly string[] = Object.freeze([
  "workspace",
  "frozen_bundle_present",
  "repairs_available",
  "lock_holder",
]);

/**
 * Every method this view reaches, and the whole of what "read-only" means for it.
 *
 * A field rather than two string literals buried in `refresh`, so the guard in the test suite is a
 * comparison against `src/test/support/protocol-methods.ts` rather than a promise about code nobody
 * re-read.
 */
export const WORKSPACE_VIEW_METHODS: readonly string[] = Object.freeze([
  WORKSPACE_SHOW_METHOD,
  WORKSPACE_VALIDATE_METHOD,
]);

/** The node a window with nothing open shows, named so a test can find it without matching prose. */
export const WORKSPACE_NO_WORKSPACE_NODE_ID = "xavet.workspace/no-workspace";

/** Which of the plan's states this workspace is in. Exactly one, and always one. */
export type WorkspaceViewState =
  /** Row 3: the window holds no folder at all. */
  | "no-workspace"
  /** Rows 4 and 6: the service could not be resolved, started, or reached. */
  | "service-unavailable"
  /**
   * Extensibility rule 5: the server did not advertise one of the two methods this view reads.
   *
   * Its own state rather than a silent fall-through to `valid`: a headline saying the workspace is
   * valid over a tree saying the method was never called is the one reading an assessor must not
   * be given, and a server advertising fewer than v1.0's five methods is precisely the case rule 5
   * exists for.
   */
  | "unsupported"
  /** Row 2: the folder is not one `workspace.open_workspace` will open. */
  | "not-an-assessment-workspace"
  /** Row 9: another process holds the workspace lock. */
  | "locked"
  /** Row 8: the workspace opened and validation has something to report. */
  | "issues"
  /** Row 7. */
  | "valid";

/** One workspace's two readings -- the whole of this view's input, and pure data. */
export interface WorkspaceReadings {
  readonly root: string;
  readonly show: MethodOutcome;
  readonly validate: MethodOutcome;
}

/** What one workspace looks like: the state, the tree, and the few values a caller acts on. */
export interface WorkspaceViewModel {
  readonly state: WorkspaceViewState;
  /** The resolved root, or `null` when there is no workspace at all. */
  readonly root: string | null;
  readonly nodes: readonly ViewNode[];
  /** Every issue both readings carried, in reading order. Never dropped, whatever the state. */
  readonly issues: readonly Issue[];
  /** The lock record the service returned, verbatim, or `null`. */
  readonly lockHolder: unknown;
  /** Row 10, as the field it is rather than a state. */
  readonly frozenBundlePresent: boolean;
  /** Row 10's other half: the repair names `workspace repair` would apply. M2Db cannot run it. */
  readonly repairsAvailable: readonly string[];
}

/** The sentence and the label for one state. Written once, so the tree and the model agree. */
function headline(state: WorkspaceViewState, readings: WorkspaceReadings | null): ViewNode {
  const id = readings === null ? WORKSPACE_NO_WORKSPACE_NODE_ID : `${readings.root}/state`;
  switch (state) {
    case "no-workspace":
      return noticeNode(id, NO_WORKSPACE_LABEL, NO_WORKSPACE_DESCRIPTION);
    case "service-unavailable":
      return unreachableHeadline(
        id,
        "The XAVET service could not be resolved, started, or reached, so nothing about this " +
          "folder can be shown. The folder itself has not been judged.",
        outcomes(readings),
      );
    case "unsupported":
      return unadvertisedHeadline(
        id,
        "The XAVET service did not advertise one of the two read-only methods this view reads, " +
          "so it was not called. Nothing about this folder has been judged.",
        outcomes(readings),
      );
    case "not-an-assessment-workspace":
      return noticeNode(id, "Not an assessment workspace", refusalMessage(readings), refusalTooltip(readings));
    case "locked":
      return noticeNode(id, "Locked", lockMessage(readings), "Another process holds this workspace's lock.");
    case "issues":
      return noticeNode(id, "Validation issues", issueSummary(readings));
    case "valid":
      return noticeNode(id, "Valid", statusOf(readings));
  }
}

/** The workspace's own `status`, which is the one thing worth saying about a healthy workspace. */
function statusOf(readings: WorkspaceReadings | null): string {
  return readings === null ? "" : stringField(readings.show, "status");
}

/**
 * Both outcomes this view reads, as the list the shared headlines take.
 *
 * Two rather than one, and the order is the reading order: either method failing is enough to say
 * nothing could be read, and the first sentence is the one worth showing.
 */
function outcomes(readings: WorkspaceReadings | null): readonly MethodOutcome[] {
  return readings === null ? [] : [readings.show, readings.validate];
}

/**
 * What `activation/detect.ts` makes of this workspace's `workspace.show`, or `null`.
 *
 * `null` covers every reading that is not an answer -- a service that could not be reached, a
 * method the server never advertised -- because neither says anything about the *folder*, and
 * `classifyWorkspaceShow` answers only that question. This is the one call that decides whether the
 * folder is an assessment workspace, in the extension that ships (Task 4's rule).
 */
function detection(readings: WorkspaceReadings | null): ReturnType<typeof classifyWorkspaceShow> | null {
  if (readings === null) {
    return null;
  }
  const result: ServiceResultJson | null = answered(readings.show);
  return result === null ? null : classifyWorkspaceShow(readings.root, result);
}

/** What `workspace.show` said when it declined to open the folder. */
function refusalMessage(readings: WorkspaceReadings | null): string {
  const codes = refusalCodes(readings);
  return codes.length === 0 ? "the service declined to open this folder" : codes.join(", ");
}

/** Every code `workspace.show`'s refusal carried. */
function refusalCodes(readings: WorkspaceReadings | null): string[] {
  const result = readings === null ? null : answered(readings.show);
  return issueCodes(result?.issues ?? []);
}

/**
 * Whether the refusal is one this client recognizes, said in the hover rather than acted on.
 *
 * `recognized` is `classifyWorkspaceShow`'s own verdict against `workspace.open_workspace`'s list
 * of "this is not an assessment workspace" codes -- read here rather than re-derived, so there is
 * one rule and one place it lives. Membership makes the diagnosis specific; a code outside it is
 * still a folder that could not be opened, and is reported as one without claiming to be understood.
 */
function refusalTooltip(readings: WorkspaceReadings | null): string {
  const detected = detection(readings);
  const recognized = detected?.kind === "not-an-assessment-workspace" && detected.recognized;
  return recognized
    ? "`workspace.show` declined to open this folder, with a code this client recognizes as " +
        "\"not an assessment workspace\". The issues are listed below."
    : "`workspace.show` declined to open this folder. This client does not recognize the code it " +
        "used, so the refusal is reported rather than interpreted. The issues are listed below.";
}

/** Who holds the lock, said in the record's own three fields. */
function lockMessage(readings: WorkspaceReadings | null): string {
  const holder: unknown = readings === null ? null : dataField(readings.validate, "lock_holder");
  if (typeof holder !== "object" || holder === null) {
    return "another process holds this workspace's lock";
  }
  const record = holder as Record<string, unknown>;
  return (
    `held by pid ${String(record["pid"])} on ${String(record["hostname"])} ` +
    `since ${String(record["acquired_at"])}`
  );
}

/** How many issues there are, which is the headline; the issues themselves are nodes below it. */
function issueSummary(readings: WorkspaceReadings | null): string {
  const count = readings === null ? 0 : collectIssues(readings).length;
  return `${String(count)} issue${count === 1 ? "" : "s"} reported by workspace.validate`;
}

/** Every issue both readings carried, in reading order. */
function collectIssues(readings: WorkspaceReadings): readonly Issue[] {
  return outcomes(readings).flatMap((outcome) => [...outcomeIssues(outcome)]);
}

/**
 * Which state one workspace is in.
 *
 * The order is the priority, and it is deliberate: what the machine could not do outranks what the
 * folder is, what the folder is outranks what is happening to it, and a lock outranks a diagnosis
 * that a lock may already have invalidated.
 */
function decideState(readings: WorkspaceReadings): WorkspaceViewState {
  if (readings.show.kind === "failed" || readings.validate.kind === "failed") {
    return "service-unavailable";
  }
  if (readings.show.kind === "unsupported" || readings.validate.kind === "unsupported") {
    // Rule 5, and its own state: a method the server never advertised was never called, so the
    // readings below describe nothing. Falling through to `valid` here would put "Valid" above a
    // tree that says the method was not asked.
    return "unsupported";
  }
  // The one place this client decides what the folder *is*, and it decides it by what the service
  // answered -- `classifyWorkspaceShow` is `activation/detect.ts`'s rule, not a second copy here.
  if (detection(readings)?.kind === "not-an-assessment-workspace") {
    return "not-an-assessment-workspace";
  }
  const holder: unknown = dataField(readings.validate, "lock_holder");
  if (holder !== null && holder !== undefined) {
    return "locked";
  }
  return collectIssues(readings).length > 0 ? "issues" : "valid";
}

/** One workspace's model, from two already-captured readings. Pure: no service, no editor, no clock. */
export function workspaceViewModel(readings: WorkspaceReadings | null): WorkspaceViewModel {
  if (readings === null) {
    return {
      state: "no-workspace",
      root: null,
      nodes: [headline("no-workspace", null)],
      issues: [],
      lockHolder: null,
      frozenBundlePresent: false,
      repairsAvailable: [],
    };
  }

  const state = decideState(readings);
  const repairs: unknown = dataField(readings.validate, "repairs_available");
  const lockHolder: unknown = dataField(readings.validate, "lock_holder") ?? null;
  return {
    state,
    root: readings.root,
    nodes: [
      headline(state, readings),
      groupNode(
        `${readings.root}/${WORKSPACE_SHOW_METHOD}`,
        WORKSPACE_SHOW_METHOD,
        outcomeNodes(`${readings.root}/${WORKSPACE_SHOW_METHOD}`, readings.show, WORKSPACE_SHOW_KEYS),
      ),
      groupNode(
        `${readings.root}/${WORKSPACE_VALIDATE_METHOD}`,
        WORKSPACE_VALIDATE_METHOD,
        outcomeNodes(
          `${readings.root}/${WORKSPACE_VALIDATE_METHOD}`,
          readings.validate,
          WORKSPACE_VALIDATE_KEYS,
        ),
      ),
    ],
    issues: collectIssues(readings),
    lockHolder,
    frozenBundlePresent: dataField(readings.validate, "frozen_bundle_present") === true,
    repairsAvailable: Array.isArray(repairs) ? repairs.map((entry) => String(entry)) : [],
  };
}

/**
 * The workspace view, as a plain node-producing object.
 *
 * No `vscode` anywhere: `getChildren` and `onDidChange` are exactly the two things a
 * `TreeDataProvider` needs, in shapes `extension.ts` can adapt in a few lines, and the whole of what
 * this class does -- read two methods, build a model, tell its listeners -- is unit-testable with
 * object literals and no child process.
 *
 * The reading, the multi-root grouping, the partial refresh and the listener set live in
 * `model.ts`'s {@link MethodViewProvider}, which is where the intake and scope views (Task 7) get
 * exactly the same ones. What is left here is the two things that are actually this view's: which
 * methods it asks for, and what it makes of the answers.
 */
export class WorkspaceViewProvider extends MethodViewProvider<WorkspaceViewModel> {
  constructor(workspaces: readonly ViewWorkspace[]) {
    super(workspaces, WORKSPACE_VIEW_METHODS);
  }

  protected build(root: string, readings: Readings): WorkspaceViewModel {
    return workspaceViewModel({
      root,
      show: reading(readings, WORKSPACE_SHOW_METHOD),
      validate: reading(readings, WORKSPACE_VALIDATE_METHOD),
    });
  }

  protected emptyNodes(): readonly ViewNode[] {
    return [headline("no-workspace", null)];
  }
}
