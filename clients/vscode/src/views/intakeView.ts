/**
 * The intake view (M2Db-2, Task 7) -- the profile the workspace tracks, as the service describes it.
 *
 * One read-only method, `intake.show`, and nothing else. `intake_service.get_profile_view` is a
 * pure read on the service side -- it takes no lock and creates no file, "a diagnosis that writes is
 * one that can change what it reports on" -- and its `data` is `_profile_view`'s five keys: the
 * profile's id, its tracked object name, its workspace-relative path, its content hash, and the
 * profile itself.
 *
 * **The profile is expanded, not summarized.** It *is* this view's subject. A node reading
 * "(a profile)" beside a chevron that led nowhere would send the assessor to open the very file the
 * Workbench exists to save them from opening, and `model.ts`'s recursion renders the whole tree for
 * free.
 *
 * **The `content_hash` is the service's, displayed and never computed.** `storage.content_digest`
 * is the digest of record and `read_content_addressed_object` is the check that it still holds; a
 * hash recomputed here would be a second implementation of an integrity check that could disagree
 * with the first, which is exactly the failure of a thick client. So this module hashes
 * nothing -- there is no `node:crypto` import to find -- and a fixture whose stated hash does not
 * match its own content is shown exactly as the service stated it.
 *
 * **"No profile imported" is a state, not a failure.** `profile-not-imported` is what a brand-new
 * workspace answers, and the service says so in as many words: "an ordinary lifecycle state the CLI
 * and M2Db's protocol both render, not an exceptional one". Rendering it as an error would tell the
 * assessor their workspace is broken when it is merely new -- so it is row 11 of the plan's state
 * table, read identically here and in the scope view.
 *
 * **A profile that cannot be read is a different state again.** `content-hash-mismatch` and
 * `profile-invalid` mean the object on record is there and is wrong, which is a thing to act on;
 * folding it into "not imported" would lose the difference between an empty workspace and a
 * corrupted one.
 *
 * Nothing here imports `vscode`; the provider is a plain node-producing shape and `extension.ts`
 * adapts it to a `TreeDataProvider`.
 */

import { Issue } from "../activation/detect";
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
  firstMessage,
  groupNode,
  noticeNode,
  outcomeIssues,
  outcomeNodes,
  reading,
  stringField,
  unadvertisedHeadline,
  unreachableHeadline,
} from "./model";

/** The `contributes.views.xavet` entry this provider is registered for. */
export const INTAKE_VIEW_ID = "xavet.intake";

/** The one read-only method this view projects. */
export const INTAKE_SHOW_METHOD = "intake.show";

/**
 * `intake.show`'s keys, in the order `docs/assessor-workbench-cli.md` section 4.2 states them.
 *
 * As everywhere in this plan, the list fixes the **order** and never the **set**: a key the service
 * adds that nothing here names is still rendered, after these five.
 */
export const INTAKE_SHOW_KEYS: readonly string[] = Object.freeze([
  "profile_id",
  "object",
  "path",
  "content_hash",
  "profile",
]);

/** Every method this view reaches, and the whole of what "read-only" means for it. */
export const INTAKE_VIEW_METHODS: readonly string[] = Object.freeze([INTAKE_SHOW_METHOD]);

/**
 * The issue code that means "this workspace is new", rather than "this workspace is broken".
 *
 * `intake_service` owns it and `scope_service` reuses it verbatim rather than coining a
 * scope-flavoured synonym, which is why one constant serves both views.
 */
export const PROFILE_NOT_IMPORTED_CODE = "profile-not-imported";

/** The node a window with nothing open shows, named so a test can find it without matching prose. */
export const INTAKE_NO_WORKSPACE_NODE_ID = "xavet.intake/no-workspace";

/** Which of the plan's states this workspace is in, for this view. Exactly one, and always one. */
export type IntakeViewState =
  /** Row 3: the window holds no folder at all. */
  | "no-workspace"
  /** Rows 4 and 6: the service could not be resolved, started, or reached. */
  | "service-unavailable"
  /** The server did not advertise `intake.show`, so this client did not call it (rule 5). */
  | "unsupported"
  /** Row 11: no profile has been imported yet -- a lifecycle state, not a failure. */
  | "no-profile"
  /** A profile is on record and could not be read: `content-hash-mismatch`, `profile-invalid`, … */
  | "unreadable"
  /** A profile is on record and was read. */
  | "imported";

/** One workspace's single reading -- the whole of this view's input, and pure data. */
export interface IntakeReadings {
  readonly root: string;
  readonly show: MethodOutcome;
}

/** What one workspace looks like: the state, the tree, and the few values a caller acts on. */
export interface IntakeViewModel {
  readonly state: IntakeViewState;
  /** The resolved root, or `null` when there is no workspace at all. */
  readonly root: string | null;
  readonly nodes: readonly ViewNode[];
  /** Every issue the reading carried. Never dropped, whatever the state. */
  readonly issues: readonly Issue[];
  /** The profile's id as the service stated it, or `""`. */
  readonly profileId: string;
  /** The service's `content_hash`, verbatim, or `""`. **Never** recomputed from `profile`. */
  readonly contentHash: string;
  /** The workspace-relative path of the tracked object, or `""`. */
  readonly objectPath: string;
}

/**
 * Which state one workspace is in.
 *
 * The order is the priority: what the machine could not do outranks what the workspace contains,
 * and "there is no profile" outranks "the profile is wrong" because the service reports the first
 * with its own code and never both.
 */
function decideState(readings: IntakeReadings): IntakeViewState {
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
      : "unreadable";
  }
  return "imported";
}

/** The sentence and the label for one state. Written once, so the tree and the model agree. */
function headline(state: IntakeViewState, readings: IntakeReadings | null): ViewNode {
  const id = readings === null ? INTAKE_NO_WORKSPACE_NODE_ID : `${readings.root}/state`;
  switch (state) {
    case "no-workspace":
      return noticeNode(id, NO_WORKSPACE_LABEL, NO_WORKSPACE_DESCRIPTION);
    case "service-unavailable":
      return unreachableHeadline(
        id,
        "The XAVET service could not be resolved, started, or reached, so nothing about this " +
          "workspace's profile can be shown. The workspace itself has not been judged.",
        outcomes(readings),
      );
    case "unsupported":
      return unadvertisedHeadline(
        id,
        `The service did not advertise ${INTAKE_SHOW_METHOD}, so this view did not call it.`,
        outcomes(readings),
      );
    case "no-profile":
      return noticeNode(
        id,
        "No profile imported",
        firstMessage(readings?.show ?? null),
        "This workspace tracks no SUT profile yet. That is an ordinary lifecycle state, not a " +
          "problem: importing one is a mutating operation and belongs to the CLI in M2Db.",
      );
    case "unreadable":
      return noticeNode(
        id,
        "Profile unreadable",
        codesOf(readings?.show ?? null).join(", "),
        "A profile is on record and the service could not read it. The issues are listed below.",
      );
    case "imported":
      return noticeNode(
        id,
        "Profile imported",
        readings === null ? "" : stringField(readings.show, "profile_id"),
      );
  }
}

/** The one outcome this view reads, as the list the shared headlines take. */
function outcomes(readings: IntakeReadings | null): readonly MethodOutcome[] {
  return readings === null ? [] : [readings.show];
}

/** One workspace's model, from an already-captured reading. Pure: no service, no editor, no clock. */
export function intakeViewModel(readings: IntakeReadings | null): IntakeViewModel {
  if (readings === null) {
    return {
      state: "no-workspace",
      root: null,
      nodes: [headline("no-workspace", null)],
      issues: [],
      profileId: "",
      contentHash: "",
      objectPath: "",
    };
  }

  const state = decideState(readings);
  return {
    state,
    root: readings.root,
    nodes: [
      headline(state, readings),
      groupNode(
        `${readings.root}/${INTAKE_SHOW_METHOD}`,
        INTAKE_SHOW_METHOD,
        outcomeNodes(`${readings.root}/${INTAKE_SHOW_METHOD}`, readings.show, INTAKE_SHOW_KEYS),
      ),
    ],
    issues: outcomeIssues(readings.show),
    profileId: stringField(readings.show, "profile_id"),
    // Read, never derived. The digest of record is `storage.content_digest`'s, computed on the
    // service side over the parsed object; this client only ever repeats it.
    contentHash: stringField(readings.show, "content_hash"),
    objectPath: stringField(readings.show, "path"),
  };
}

/**
 * The intake view, as a plain node-producing object.
 *
 * The reading, the multi-root grouping, the partial refresh and the listener set are
 * `model.ts`'s {@link MethodViewProvider}; what is left here is which method this view asks for and
 * what it makes of the answer.
 */
export class IntakeViewProvider extends MethodViewProvider<IntakeViewModel> {
  constructor(workspaces: readonly ViewWorkspace[]) {
    super(workspaces, INTAKE_VIEW_METHODS);
  }

  protected build(root: string, readings: Readings): IntakeViewModel {
    return intakeViewModel({ root, show: reading(readings, INTAKE_SHOW_METHOD) });
  }

  protected emptyNodes(): readonly ViewNode[] {
    return [headline("no-workspace", null)];
  }
}
