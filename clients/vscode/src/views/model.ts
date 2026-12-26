/**
 * The pure `Result` -> tree-node mapping every read-only view is built from (M2Db-2, Task 6).
 *
 * A view in this extension is a *projection*, and that word is meant literally: the service's own
 * JSON tree, laid out as nodes, with nothing added, nothing computed and nothing renamed. Four
 * decisions carry that, and each has an obvious alternative that would quietly make this a thick
 * client.
 *
 * **Keys are rendered as the service named them.** No display names, no title-casing, no
 * `workspace_version` -> "Workspace version". The CLI and the extension are two front ends over one
 * service layer, and the assessor comparing a view against `xavet --format json` must be reading the
 * *same* vocabulary. A prettier label is a second name for one thing, and the day the service adds a
 * key nobody has invented a label for, the view would either drop it or invent one.
 *
 * **The key list fixes the order, never the set.** {@link resultNodes} takes the contract's stated
 * keys and renders those first, then **every remaining key present in the response**. `objects` and
 * `last_operation.detail` are open-ended mappings on the service side, and M2Dc adds methods whose
 * `data` this plan has never seen. A view written against a hard-coded list would show a shrinking
 * fraction of the truth while looking complete.
 *
 * **Issues are nodes, alongside data rather than instead of it.** `workspace.validate` returns
 * `Result(data=..., issues=...)` -- `plan_service.get_plan_review_view` likewise -- so a view that
 * emptied itself on `ok: false` would hide the descriptor at the moment the assessor most needs to
 * read it. And a *failed* result with no data at all still has its issues, which are then the only
 * thing there is to show.
 *
 * **Nothing here computes anything the service already stated.** No hash is recomputed, no status is
 * inferred, no issue is summarized into a verdict. A recomputed digest would be a second
 * implementation of an integrity check, which is exactly what is kept out of a thin client.
 *
 * Nothing in this file imports `vscode`. The unit tier is plain Mocha under plain Node, where a
 * compiled `require("vscode")` throws `MODULE_NOT_FOUND`; `extension.ts` adapts these nodes to a
 * `TreeDataProvider`.
 */

import { Issue, ServiceResultJson, isServiceResult } from "../activation/detect";
import { Disposable } from "../activation/trust";
import { NO_WORKSPACE_DESCRIPTION, WorkspaceService } from "../activation/workbench";
import { messageOf } from "../service/process";

/** What a node *is*, which is what an adapter turns into an icon and a collapsible state. */
export type ViewNodeKind =
  /** A key from the service's tree: a scalar beside its name, or a mapping/array to expand. */
  | "field"
  /** A heading the view introduced -- a method's results, a workspace in a multi-root window. */
  | "group"
  /** One `Issue`, rendered as itself. */
  | "issue"
  /** Something the *view* has to say: a state, a method the server did not advertise, a failure. */
  | "notice";

/**
 * One node of a read-only tree.
 *
 * Every field is required rather than optional -- `""` for "nothing to show" -- because
 * `exactOptionalPropertyTypes` makes an absent property and a present `undefined` different things,
 * and a tree shape that distinguished them would be a distinction no reader of this view can see.
 */
export interface ViewNode {
  /** Stable and unique within one tree; an adapter uses it to keep expansion state across refreshes. */
  readonly id: string;
  /** The primary text -- for a `field`, the service's own key. */
  readonly label: string;
  /** The value shown beside the label, or `""`. */
  readonly description: string;
  /** The hover text, or `""`. */
  readonly tooltip: string;
  readonly kind: ViewNodeKind;
  readonly children: readonly ViewNode[];
  /**
   * A URI this node opens as a read-only document, when it has one (M2Db-2, Task 9).
   *
   * A **string**, not a `vscode.Uri`: this tier cannot load the editor API, and the adapter in
   * `extension.ts` is the one place that parses it. Absent on every node but the plan view's
   * artifacts, and absent rather than empty, so a node that opens nothing carries nothing.
   */
  readonly open?: string;
}

/** What a scalar looks like in a tree. `null` is rendered, not hidden: an absent key is different. */
export function describeScalar(value: unknown): string {
  if (value === null) {
    return "null";
  }
  if (typeof value === "string") {
    return value;
  }
  // `String` rather than `JSON.stringify`: a number or a boolean is its own text, and a quoted
  // `"true"` would suggest the service sent a string when it sent a boolean.
  return String(value as number | boolean);
}

/** Whether `value` is a JSON object -- a mapping to expand rather than a scalar to show. */
export function isMapping(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * How many entries a container holds, said in words rather than left blank.
 *
 * Both forms are written out rather than derived by appending an `s`: "entry" pluralises to
 * "entries", and an array of two used to read `(2 entrys)`.
 */
function describeContainer(count: number, one: string, many: string): string {
  if (count === 0) {
    return `(empty)`;
  }
  return `(${String(count)} ${count === 1 ? one : many})`;
}

/**
 * One key of a service tree, as a node -- recursively, for the whole subtree beneath it.
 *
 * The recursion is what makes `last_operation.detail` and `objects` render at all: both are
 * open-ended mappings whose keys this client has no list of and must not need one for.
 */
export function fieldNode(id: string, label: string, value: unknown): ViewNode {
  if (Array.isArray(value)) {
    const children = value.map((entry, index) =>
      fieldNode(`${id}/${String(index)}`, `[${String(index)}]`, entry),
    );
    return {
      id,
      label,
      description: describeContainer(children.length, "entry", "entries"),
      tooltip: "",
      kind: "field",
      children,
    };
  }
  if (isMapping(value)) {
    const children = Object.keys(value).map((key) => fieldNode(`${id}/${key}`, key, value[key]));
    return {
      id,
      label,
      description: describeContainer(children.length, "key", "keys"),
      tooltip: "",
      kind: "field",
      children,
    };
  }
  return { id, label, description: describeScalar(value), tooltip: "", kind: "field", children: [] };
}

/** A heading the view introduced, with whatever belongs under it. */
export function groupNode(
  id: string,
  label: string,
  children: readonly ViewNode[],
  description = "",
): ViewNode {
  return { id, label, description, tooltip: "", kind: "group", children };
}

/** Something the view itself has to say: a state, an unadvertised method, a failure. */
export function noticeNode(id: string, label: string, description: string, tooltip = ""): ViewNode {
  return { id, label, description, tooltip, kind: "notice", children: [] };
}

/**
 * Every `Issue` as its own node.
 *
 * `location` is `""` exactly when the problem is the workspace itself rather than one path inside
 * it, and `Issue.to_json()` always emits the key -- so an empty string is a *stated* scope, not a
 * missing value, and it is said in words rather than rendered as a blank.
 *
 * The `#` is what keeps these ids out of {@link fieldNode}'s namespace. `fieldNode` joins a key onto
 * its parent with `/`, so a `data` mapping carrying a key literally named `issues` would otherwise
 * produce exactly these ids beside them -- and VS Code rejects a duplicate `TreeItem.id`. No v1.0
 * method's `data` carries that key, but this module renders keys it was never told about rather than
 * dropping them, so "never sent today" is not a property it may rely on. The separation holds for any
 * key at all, `#` included: every `fieldNode` id under `idPrefix` starts `${idPrefix}/`, and these
 * start `${idPrefix}#`.
 */
export function issueNodes(idPrefix: string, issues: readonly Issue[]): ViewNode[] {
  return issues.map((issue, index) => ({
    id: `${idPrefix}#issues/${String(index)}`,
    label: issue.code,
    description: issue.message,
    tooltip:
      issue.location === ""
        ? `${issue.code} (workspace-wide): ${issue.message}`
        : `${issue.code} at ${issue.location}: ${issue.message}`,
    kind: "issue" as const,
    children: [],
  }));
}

/**
 * The nodes for one service `Result`: its `data`, then its `issues`.
 *
 * `knownKeys` orders what the contract states (`docs/assessor-workbench-cli.md` section 4.2); every
 * other key the response carries follows, in the order the service sent it. Neither half is dropped
 * and neither is invented.
 */
export function resultNodes(
  idPrefix: string,
  result: ServiceResultJson,
  knownKeys: readonly string[],
): ViewNode[] {
  const nodes: ViewNode[] = [];
  const data: unknown = result.data;
  if (isMapping(data)) {
    const remaining = Object.keys(data).filter((key) => !knownKeys.includes(key));
    for (const key of [...knownKeys.filter((key) => key in data), ...remaining]) {
      nodes.push(fieldNode(`${idPrefix}/${key}`, key, data[key]));
    }
  } else if (data !== null && data !== undefined) {
    // The service is contracted to send a mapping or `null` for every v1.0 method; anything else is
    // still shown rather than swallowed, because a view that hides what it did not expect is a view
    // that cannot be debugged.
    nodes.push(fieldNode(`${idPrefix}/data`, "data", data));
  }

  if (result.issues.length > 0) {
    nodes.push(
      groupNode(
        `${idPrefix}#issues`,
        `Issues (${String(result.issues.length)})`,
        issueNodes(idPrefix, result.issues),
      ),
    );
  }
  return nodes;
}

/**
 * One workspace, in exactly as much of `WorkspaceSession`'s shape as a view reads.
 *
 * Structural on purpose: `WorkspaceSession` satisfies it without knowing this module exists, and a
 * test satisfies it with an object literal and no child process anywhere.
 */
export interface ViewWorkspace {
  /** Absolute and already resolved -- exactly what goes on the wire (protocol §3.2). */
  readonly root: string;
  /** This workspace's service, started on first ask. May throw when there is no executable. */
  service(): WorkspaceService;
}

/** What asking one workspace for one method came to. Never an exception; a view cannot catch one. */
export type MethodOutcome =
  | { readonly kind: "answered"; readonly method: string; readonly result: ServiceResultJson }
  | { readonly kind: "unsupported"; readonly method: string; readonly message: string }
  | { readonly kind: "failed"; readonly method: string; readonly message: string };

/**
 * Ask one workspace for one read-only method.
 *
 * The handshake first, because the capability list does not exist before it; the membership check
 * second, because extensibility rule 5 makes the advertised list the only authority on what exists
 * and `server_version` gates nothing; the call last. Every failure on the way is an *outcome* --
 * a view that rejected would take a multi-root window's other folders down with it.
 *
 * Deliberately not shared with `commands/table.ts`'s own `ask`, which reports through a `Notifier`
 * and answers in the command layer's vocabulary: importing this from there would point the command
 * layer at the view layer, and importing that here would point the view layer at the commands. The
 * eight lines they have in common are cheaper than either inversion.
 */
export async function askMethod(workspace: ViewWorkspace, method: string): Promise<MethodOutcome> {
  try {
    const service = workspace.service();
    await service.start();
    if (!service.supports(method)) {
      return {
        kind: "unsupported",
        method,
        message:
          `the XAVET service for ${workspace.root} did not advertise ${JSON.stringify(method)}, ` +
          "so this view will not call it",
      };
    }
    const reply: unknown = await service.call(method);
    if (!isServiceResult(reply)) {
      return {
        kind: "failed",
        method,
        message:
          `the XAVET service answered ${JSON.stringify(method)} with something that is not a ` +
          "service result (`ok`, `data`, `issues`); nothing about this workspace can be shown from it",
      };
    }
    return { kind: "answered", method, result: reply };
  } catch (cause: unknown) {
    return { kind: "failed", method, message: messageOf(cause) };
  }
}

/** The nodes for one method's outcome: its tree, or the reason there is none. */
export function outcomeNodes(
  idPrefix: string,
  outcome: MethodOutcome,
  knownKeys: readonly string[],
): ViewNode[] {
  if (outcome.kind === "answered") {
    return resultNodes(idPrefix, outcome.result, knownKeys);
  }
  return [noticeNode(`${idPrefix}/${outcome.kind}`, outcome.method, outcome.message, outcome.message)];
}

/**
 * What one workspace's methods answered, keyed by the method name that was asked.
 *
 * A map rather than a positional tuple because {@link MethodViewProvider} is generic over how many
 * methods a view reads -- one for intake and scope, two for the workspace view -- and a view that
 * looked its readings up by position would break the day a method was inserted before it.
 */
export type Readings = ReadonlyMap<string, MethodOutcome>;

/**
 * As much of a view model as the shared provider machinery reads.
 *
 * `state` is a plain `string` here and a closed union in each view: a union of string literals *is*
 * a string, so the constraint costs each view nothing and the machinery never has to know the
 * states -- which is the whole reason each view can name its own without a shared enumeration.
 */
export interface ViewModelBase {
  /** Which of the plan's states this workspace is in, for this view. Exactly one, and always one. */
  readonly state: string;
  /** The resolved root, or `null` when there is no workspace at all. */
  readonly root: string | null;
  readonly nodes: readonly ViewNode[];
}

/** The outcome `method` came to, or a failure saying it was never asked -- never `undefined`. */
export function reading(readings: Readings, method: string): MethodOutcome {
  return (
    readings.get(method) ?? {
      kind: "failed",
      method,
      message: `this view never asked for ${JSON.stringify(method)}, so there is nothing to show`,
    }
  );
}

/**
 * What every view tells a window that has no folder open -- row 3, in one place rather than four.
 *
 * Declared in `activation/workbench.ts` because the window-level `NO_WORKSPACE_MESSAGE` ends with
 * this same sentence and the two must not drift; re-exported here because a view reads its
 * vocabulary from this module.
 */
export { NO_WORKSPACE_DESCRIPTION };

/** The label beside it. Extracted for the same reason the description was, and just as late. */
export const NO_WORKSPACE_LABEL = "No workspace open";

/** The `Result` an outcome carried, or `null` when it did not carry one. */
export function answered(outcome: MethodOutcome): ServiceResultJson | null {
  return outcome.kind === "answered" ? outcome.result : null;
}

/** Every code a set of issues carried, in order -- the short form of a refusal. */
export function issueCodes(issues: readonly Issue[]): string[] {
  return issues.map((issue) => issue.code);
}

/** The first issue's message, or `""`. What a headline says when a code alone would not explain. */
export function firstIssueMessage(issues: readonly Issue[]): string {
  return issues[0]?.message ?? "";
}

/**
 * An outcome's `data` as a mapping, or `null` when the reading carried none to read.
 *
 * One spelling of "reach into what the service answered", where each of the four views had grown
 * its own -- two of them re-implementing {@link isMapping} inline beside a cast.
 */
export function outcomeData(outcome: MethodOutcome): Record<string, unknown> | null {
  const data: unknown = answered(outcome)?.data;
  return isMapping(data) ? data : null;
}

/** One key of an outcome's `data`, or `undefined` when there is no data to read it from. */
export function dataField(outcome: MethodOutcome, key: string): unknown {
  return outcomeData(outcome)?.[key];
}

/** The same key as a string, or `""` -- which is what a label with nothing to say shows. */
export function stringField(outcome: MethodOutcome, key: string): string {
  const value: unknown = dataField(outcome, key);
  return typeof value === "string" ? value : "";
}

/**
 * Every issue an outcome carried, in reading order.
 *
 * `null` and an outcome that never answered are the same thing here -- no issues -- because a view
 * with no workspace and a view whose service could not be reached both have nothing to list.
 */
export function outcomeIssues(outcome: MethodOutcome | null): readonly Issue[] {
  return outcome === null ? [] : (answered(outcome)?.issues ?? []);
}

/** Every issue code the reading carried, which is what a headline says in one line. */
export function codesOf(outcome: MethodOutcome | null): string[] {
  return issueCodes(outcomeIssues(outcome));
}

/** The service's own first sentence about this state, rather than one invented here. */
export function firstMessage(outcome: MethodOutcome | null): string {
  return firstIssueMessage(outcomeIssues(outcome));
}

/**
 * The first outcome that came to `kind`, in its own words -- `""` when none did.
 *
 * A view that reads two methods has two chances to be told why nothing could be read, and the first
 * sentence is the one worth showing; a view that reads one hands a single-element list.
 */
function messageOfKind(
  outcomes: readonly MethodOutcome[],
  kind: "failed" | "unsupported",
): string {
  for (const outcome of outcomes) {
    if (outcome.kind !== "answered" && outcome.kind === kind) {
      return outcome.message;
    }
  }
  return "";
}

/**
 * Row 4's headline: the service could not be reached, so nothing was judged.
 *
 * Written here for the same reason {@link MethodViewProvider} is: four views said this four times,
 * byte-identical apart from the noun, and the fourth had already drifted. `tooltip` is the caller's
 * because it is the only part that is genuinely about *that* view's subject.
 */
export function unreachableHeadline(
  id: string,
  tooltip: string,
  outcomes: readonly MethodOutcome[],
): ViewNode {
  return noticeNode(id, "Service unavailable", messageOfKind(outcomes, "failed"), tooltip);
}

/**
 * Rule 5's headline: a method the server never advertised was never called.
 *
 * Same sharing, and the same drift it repairs -- one of the four labelled this state "Method not
 * advertised" where the others said "Method unavailable", so the extension had two names for one
 * state depending on which panel the assessor was looking at.
 */
export function unadvertisedHeadline(
  id: string,
  tooltip: string,
  outcomes: readonly MethodOutcome[],
): ViewNode {
  return noticeNode(id, "Method unavailable", messageOfKind(outcomes, "unsupported"), tooltip);
}

/**
 * The machinery every read-only view in this plan shares: read, model, publish, hand out.
 *
 * The three views differ in exactly two things -- which methods they ask for, and what they make of
 * the answers -- and agree on everything else: one model per workspace in the window's own folder
 * order, a partial refresh that keeps what it did not re-read, a multi-root window grouped by
 * resolved root, and listeners told once per refresh. Written once per view, those would be three
 * places for "one workspace's failure took the other's view down with it" to come back.
 *
 * The reads are sequential rather than concurrent, and that is deliberate: each workspace owns a
 * separate service process, but the models are read as a list and a half-updated one is worse than
 * a slightly slower refresh.
 *
 * No `vscode` here either. `getChildren`, `onDidChange` and `refresh` are exactly the three things
 * `extension.ts`'s `treeView()` adapter needs, and it needs nothing else.
 */
export abstract class MethodViewProvider<M extends ViewModelBase> {
  private readonly workspaces: readonly ViewWorkspace[];
  private models_: readonly M[] = [];
  private readonly listeners = new Set<() => void>();
  /** Whatever refresh is already running, so the next one starts where it left off. */
  private pending: Promise<void> = Promise.resolve();
  /** Every method this view asks each workspace for, in ask order. Read-only, every one of them. */
  protected readonly methods: readonly string[];

  protected constructor(workspaces: readonly ViewWorkspace[], methods: readonly string[]) {
    this.workspaces = workspaces;
    this.methods = methods;
  }

  /** One workspace's model, from what its methods answered. Pure: no service, no editor, no clock. */
  protected abstract build(root: string, readings: Readings): M;

  /** What the tree shows when the window holds no workspace at all -- row 3 of the state table. */
  protected abstract emptyNodes(): readonly ViewNode[];

  /** What each workspace currently looks like, in the window's own folder order. */
  get models(): readonly M[] {
    return this.models_;
  }

  /**
   * The children of `node`, or the tree's top level when there is none.
   *
   * A single-folder window shows that workspace's nodes directly; a multi-root window groups by
   * resolved root, because several assessment workspaces sharing an editor share nothing else and
   * one of them failing must not look like the other's problem.
   */
  getChildren(node?: ViewNode): readonly ViewNode[] {
    if (node !== undefined) {
      return node.children;
    }
    if (this.models_.length === 0) {
      return this.emptyNodes();
    }
    const only = this.models_[0];
    if (this.models_.length === 1 && only !== undefined) {
      return only.nodes;
    }
    return this.models_.map((model) =>
      groupNode(String(model.root), String(model.root), model.nodes, model.state),
    );
  }

  /** Subscribe to "the tree changed". The returned handle unsubscribes, once. */
  onDidChange(listener: () => void): Disposable {
    this.listeners.add(listener);
    return {
      dispose: (): void => {
        this.listeners.delete(listener);
      },
    };
  }

  /**
   * Re-read the workspaces named in `roots`, or every one of them.
   *
   * Serialized against whatever refresh is already running, and deliberately: the editor's first
   * `getChildren` and the `xavet.refresh` command can arrive together, and two overlapping reads
   * would both snapshot the *same* `models_` and then race to assign it -- so a partial refresh
   * landing last would drop the full one's freshly-read workspaces, and the service would be asked
   * the same read-only methods twice at once. Chaining is enough: each read starts from what the
   * previous one left, which is the whole reason `previous` exists.
   */
  refresh(roots?: readonly string[]): Promise<void> {
    const next = this.pending.then(
      async () => this.readInto(roots),
      async () => this.readInto(roots),
    );
    this.pending = next.catch(() => undefined);
    return next;
  }

  /** One refresh pass, with nothing else reading or assigning `models_` while it runs. */
  private async readInto(roots?: readonly string[]): Promise<void> {
    const previous = new Map(this.models_.map((model) => [model.root, model]));
    const models: M[] = [];
    for (const workspace of this.workspaces) {
      if (roots !== undefined && !roots.includes(workspace.root)) {
        // Kept as it was, or absent: `models` holds what has actually been read, so a workspace a
        // partial refresh skipped never appears as an empty one it is not.
        const kept = previous.get(workspace.root);
        if (kept !== undefined) {
          models.push(kept);
        }
        continue;
      }
      const readings = new Map<string, MethodOutcome>();
      for (const method of this.methods) {
        readings.set(method, await askMethod(workspace, method));
      }
      models.push(this.build(workspace.root, readings));
    }
    this.models_ = models;
    for (const listener of [...this.listeners]) {
      // One adapter throwing is that adapter's problem: swallowing it here is what keeps the other
      // views -- and the rest of this refresh -- from being taken down by it. There is no `Notifier`
      // at this layer, so it goes where an unhandled listener fault would have gone anyway.
      try {
        listener();
      } catch (cause: unknown) {
        console.error("a XAVET Assessor Workbench view listener failed", cause);
      }
    }
  }
}

/**
 * `children`, with the ones `keys` names first and in that order, then everything else as it came.
 *
 * The same rule {@link resultNodes} applies to a `Result`'s top level, applied one level deeper --
 * `scope.show` nests the resolver's four stated keys under `scope`, and a mapping's key order is
 * not a contract while `scope_service.SCOPE_KEYS` is. The *set* stays derived: a fifth resolver key
 * appears after these four rather than vanishing.
 */
export function orderedChildren(
  children: readonly ViewNode[],
  keys: readonly string[],
): ViewNode[] {
  const known = keys
    .map((key) => children.find((child) => child.label === key))
    .filter((child): child is ViewNode => child !== undefined);
  return [...known, ...children.filter((child) => !keys.includes(child.label))];
}

/** `nodes`, with the one whose id is `id` replaced by `replace(it)`. Every other node is untouched. */
export function replaceNode(
  nodes: readonly ViewNode[],
  id: string,
  replace: (node: ViewNode) => ViewNode,
): ViewNode[] {
  return nodes.map((node) => (node.id === id ? replace(node) : node));
}
