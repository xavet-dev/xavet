/**
 * Root resolution and workspace detection (M2Db-2, Task 4).
 *
 * Two questions, both of which have an obvious wrong answer.
 *
 * **"Where is this workspace?"** Protocol §3.2 is explicit: the server resolves `root` *not at all*
 * and takes it exactly as the client wrote it. A relative root is not refused -- it is **answered**,
 * against the server process's own working directory, which in this extension is the extension's
 * own installation directory (`service/process.ts`'s `SERVICE_WORKING_DIRECTORY`, pinned there so
 * that no workspace can put code on the child's `sys.path`) -- a directory that has nothing to do
 * with any workspace, and answers for none of them. The client can then neither predict nor verify
 * which workspace was described, and the params schema deliberately requires only a non-empty
 * string, with a server-side test pinning that the constraint stays unenforced. So absoluteness is
 * *this side's* obligation.
 *
 * And it is `realpath`, not `isAbsolute`. `workspaceFolders[].uri.fsPath` is already absolute, so an
 * absoluteness check alone would pass and change nothing. What §3.2 actually warns about is a
 * **symlinked** root: `xavet` resolves `-w` with `Path.resolve()` while the protocol resolves
 * nothing, and on macOS the system temporary directory is itself a symlink -- so an unresolved root
 * makes the two front ends disagree about a link rather than about the contract. The resolution
 * happens **once per folder, per build** -- a build being what activation, a folder change and a
 * resolution-changing setting change each run -- and that one value is the workspace's identity for
 * every call that build makes. Never once per call.
 *
 * **"Is this folder an assessment workspace?"** By asking `workspace.show`, and by nothing else. Not
 * by looking for a file named `workspace.yaml`: that name is common enough that finding one proves
 * nothing and failing to find one proves less, while `workspace.open_workspace`
 * (`tools/assessment/workbench/workspace.py`) already distinguishes the cases by name, with
 * stable codes, on the side of the boundary that owns the answer. {@link classifyWorkspaceShow} is
 * the whole of that rule and the only copy of it; `views/workspaceView.ts` calls it with the
 * reading it already made, so the rule runs in the extension that ships rather than only under a
 * test. Making the *call* is the view's, because the view is what needs the answer -- an activation
 * that asked eagerly would spawn a service process in every window that never opens the Workbench.
 *
 * Both halves are pure functions over injected ports. Nothing here imports `vscode` -- the unit tier
 * is plain Mocha under plain Node, where a compiled `require("vscode")` throws `MODULE_NOT_FOUND`.
 */

import * as path from "node:path";

import { messageOf } from "../service/process";

/** One workspace folder, as much of `vscode.WorkspaceFolder` as this module reads. */
export interface FolderRef {
  readonly uri: { readonly fsPath: string };
}

/** `workspace.workspaceFolders`, which is `undefined` -- not empty -- when no folder is open. */
export type FolderList = readonly FolderRef[];

/** `fs.realpathSync.native`, or whatever `extension.ts` hands in. May throw; that is expected. */
export type RealPath = (candidate: string) => string;

/** A workspace folder with its root settled, plus whatever went wrong on the way. */
export interface ResolvedFolder {
  /** The value that goes on the wire, unchanged, for every call about this folder. */
  readonly root: string;
  /** The path the editor gave, kept for diagnostics -- a symlink is worth naming in a message. */
  readonly folderPath: string;
  /** Whether {@link root} is absolute, which is the whole of §3.2's client obligation. */
  readonly usable: boolean;
  /** What stopped this from being a clean resolution, or `null` when nothing did. */
  readonly problem: string | null;
}

/**
 * Resolve every open folder's root, once.
 *
 * A resolver that throws -- `realpathSync` does, for a path that does not exist yet -- is not fatal:
 * the folder the editor gave is still absolute and still describable, so the fallback is that path
 * with the failure recorded. What *is* fatal to a folder is a root that is not absolute, because
 * §3.2 would have the server answer it against a directory this client cannot see.
 */
export function resolveWorkspaceRoots(
  folders: FolderList | undefined,
  realpath: RealPath,
): ResolvedFolder[] {
  return (folders ?? []).map((folder) => resolveOne(folder.uri.fsPath, realpath));
}

/** One folder's root, and the honest account of how it was arrived at. */
function resolveOne(folderPath: string, realpath: RealPath): ResolvedFolder {
  let root = folderPath;
  let problem: string | null = null;
  try {
    root = realpath(folderPath);
  } catch (cause: unknown) {
    problem =
      `${folderPath} could not be resolved to a real path ` +
      `(${messageOf(cause)}); ` +
      "the folder's own path is used instead";
  }

  const usable = path.isAbsolute(root);
  if (!usable && problem === null) {
    problem =
      `${folderPath} resolved to ${JSON.stringify(root)}, which is not absolute. The XAVET ` +
      "service resolves nothing on a client's behalf and would answer a relative root against " +
      "its own working directory, describing a workspace this window cannot identify.";
  }
  return { root, folderPath, usable, problem };
}

/** The one method the workspace view asks first, and the only reason a service is spawned at all. */
export const WORKSPACE_SHOW_METHOD = "workspace.show";

/**
 * The workspace view's second read, named here beside its sibling.
 *
 * This module is the only one both the view layer and the command layer already depend on, and the
 * two of them plus the Extension Host guard had grown nine string literals between them. One
 * spelling, in the module that owns the first.
 */
export const WORKSPACE_VALIDATE_METHOD = "workspace.validate";

/** One entry of a `Result`'s `issues`, exactly as `Issue.to_json()` emits it. */
export interface Issue {
  readonly code: string;
  readonly message: string;
  readonly location: string;
}

/** A service `Result` as the protocol delivers it: `ok`, `data`, `issues`, verbatim. */
export interface ServiceResultJson {
  readonly ok: boolean;
  readonly data: unknown;
  readonly issues: readonly Issue[];
}

/**
 * Whether a reply is shaped like a service result -- **including every entry of `issues`**.
 *
 * A structural check rather than trust: the protocol's own schema already validates this on the way
 * out, so a reply failing it means the thing on the other end of the pipe is not the service this
 * client thinks it is -- worth saying, rather than crashing on a missing property halfway through
 * building a tree. The entries are checked one by one for exactly that reason: `Array.isArray`
 * alone lets `issues: [null]` through, and the first `each.code` two layers up then throws a
 * `TypeError` out of a view.
 */
export function isServiceResult(value: unknown): value is ServiceResultJson {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const candidate = value as { ok?: unknown; data?: unknown; issues?: unknown };
  return (
    typeof candidate.ok === "boolean" &&
    "data" in candidate &&
    Array.isArray(candidate.issues) &&
    candidate.issues.every(isIssue)
  );
}

/** Whether one entry of `issues` is an {@link Issue}: three strings, exactly as `to_json()` emits. */
function isIssue(value: unknown): value is Issue {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const candidate = value as { code?: unknown; message?: unknown; location?: unknown };
  return (
    typeof candidate.code === "string" &&
    typeof candidate.message === "string" &&
    typeof candidate.location === "string"
  );
}

/**
 * The codes `workspace.open_workspace` uses to say "this is not an assessment workspace".
 *
 * Taken from the docstring of `open_workspace`, which lists them together. They are what
 * lets the message be *specific*; a refusal carrying some other code is still a folder that could
 * not be opened, and is reported as one without claiming to be understood.
 */
export const NOT_A_WORKSPACE_CODES: readonly string[] = Object.freeze([
  "workspace-not-found",
  "workspace-manifest-unreadable",
  "workspace-manifest-invalid",
  "unsupported-workspace-version",
  "unknown-workspace-status",
]);

/** What one `workspace.show` answer says a folder is. */
export type WorkspaceDetection =
  | {
      readonly kind: "assessment-workspace";
      readonly root: string;
      readonly data: unknown;
      readonly issues: readonly Issue[];
    }
  | {
      readonly kind: "not-an-assessment-workspace";
      readonly root: string;
      readonly issues: readonly Issue[];
      /** Whether at least one issue code is one of {@link NOT_A_WORKSPACE_CODES}. */
      readonly recognized: boolean;
      readonly message: string;
    };

/**
 * Decide what `root` is, from what `workspace.show` answered about it.
 *
 * Pure, and the **only** implementation of the rule in this client: `views/workspaceView.ts` calls
 * it on the path that ships, so "the folder is confirmed by asking the service, never by looking
 * for a file called `workspace.yaml`" is a property of the running extension rather than of a
 * module only a test can reach. A `workspace.show` that could not be *made* -- no executable, a
 * dead process, a reply that is not a service result -- never arrives here: that is the caller's
 * `service-unavailable`, because it describes the machine rather than the folder.
 */
export function classifyWorkspaceShow(root: string, answer: ServiceResultJson): WorkspaceDetection {
  const issues = [...answer.issues];
  if (answer.ok) {
    return { kind: "assessment-workspace", root, data: answer.data, issues };
  }
  const recognized = issues.some((each) => NOT_A_WORKSPACE_CODES.includes(each.code));
  return {
    kind: "not-an-assessment-workspace",
    root,
    issues,
    recognized,
    message: refusal(root, issues),
  };
}

/** The sentence shown for a folder the service would not open. Ended, whether or not it detailed. */
function refusal(root: string, issues: readonly Issue[]): string {
  const detail = issues.map((each) => `${each.code}: ${each.message}`).join("; ");
  return (
    `${root} is not an assessment workspace the Workbench can open` +
    (detail.length > 0 ? `: ${detail}.` : ".")
  );
}
