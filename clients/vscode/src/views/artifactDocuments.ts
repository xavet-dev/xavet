/**
 * Read-only artifact virtual documents (M2Db-2, Task 9).
 *
 * The plan view renders every generated artifact's `content` as tree nodes; this module turns each
 * of them into a **document** -- something an assessor can read top to bottom, search, fold and
 * diff in the editor they already have. It is the last read-only surface M2Db-2 owes.
 *
 * **Read-only means unreachable, not merely unused.** A VS Code
 * `TextDocumentContentProvider` produces documents the editor will not let anyone save, and the way
 * to lose that guarantee is to reach for a `FileSystemProvider` or a `WorkspaceEdit` instead.
 * Neither name appears in this module or in `extension.ts`, and `artifactDocuments.test.ts` asserts
 * that as a source scan rather than trusting it as a convention. The provider's whole prototype is
 * two reading methods, and that too is pinned.
 *
 * **The documents are opened by URI, and the URI *is* the identity** --
 * `xavet-artifact:/<name>.json?root=<absolute root>`, built and read by `views/artifactUri.ts`,
 * which both this module and `planView.ts` import.
 *
 * **A document shows the reading the tree beside it is showing, and keeps showing it.** VS Code
 * caches a virtual document's text and re-requests it only when the provider announces that URI
 * changed, so this provider subscribes to the plan view and announces, on every re-read, every
 * artifact URI the new reading carries **and every one the previous reading carried**. Without
 * that, an `xavet.refresh` would leave an open artifact on its first-read text with no way back
 * short of reloading the window -- and a document opened before the plan view's first read would
 * stay `no-workspace` forever. The union rather than the current set, because a reading that
 * carries *no* artifacts is a reading with nothing to announce, and a dead service, an
 * unadvertised method and an unreadable bundle all produce exactly that.
 *
 * **The name set is derived, never pinned.** Six artifacts ship today. Nothing here counts them:
 * a URI is built for whatever key `plan.show`'s `artifacts` mapping carried, and a seventh
 * generated artifact opens the day the service starts sending one.
 *
 * **Every `content_hash` is the service's, displayed and never computed.** This module imports no
 * hashing primitive and calls none -- a second digest implementation in a thin client is exactly
 * what is ruled out, and the value shown is `storage.content_digest`'s or it is nothing.
 *
 * **A document that cannot be shown says so, in JSON.** An absent plan, a root this window does not
 * hold, a name the response never carried and a URI this module cannot read are four different
 * things to be told (the plan's row 15). Each renders as a small JSON object rather than as prose,
 * because the document opens as `.json` and prose would bury the real problem under syntax errors.
 *
 * Pure: no `vscode`, no filesystem. `extension.ts` adapts this to
 * `workspace.registerTextDocumentContentProvider`.
 */

import { Disposable } from "../activation/trust";
import {
  ARTIFACT_URI_SCHEME,
  ARTIFACT_URI_SUFFIX,
  ArtifactIdentity,
  ROOT_PARAMETER,
  artifactUri,
  parseArtifactUri,
} from "./artifactUri";
import { PlanViewModel } from "./planView";
import { renderJson } from "./render";

/** Why a document says what it says. */
export type ArtifactDocumentState =
  /** The artifact was found and its content is rendered. */
  | "artifact"
  /** The URI is not one of ours, or carries no identity. */
  | "unreadable-uri"
  /** This window holds no plan reading for that root. */
  | "no-workspace"
  /** There is a reading for that root and it carries no artifacts at all. */
  | "no-plan"
  /** There are artifacts and none of them is called that. */
  | "unknown-artifact";

/** One opened document: what it is, and the text the editor shows. */
export interface ArtifactDocument {
  readonly state: ArtifactDocumentState;
  /** The root the URI named, or `""` when it named none. */
  readonly root: string;
  /** The artifact the URI named, or `""` when it named none. */
  readonly name: string;
  /** The service's `object` for this artifact, or `""`. Read, never derived. */
  readonly object: string;
  /** The service's `path` for this artifact, or `""`. Read, never derived. */
  readonly path: string;
  /** The service's `content_hash` for this artifact, or `""`. Read, never computed. */
  readonly contentHash: string;
  /** The document's text. Always valid JSON, whatever the state. */
  readonly text: string;
}

/**
 * Where the artifacts come from: whatever the plan view has already read.
 *
 * Narrow rather than `PlanViewProvider` itself -- the documents read the models and subscribe to
 * their changes, and nothing else -- so a test satisfies it with an object literal.
 */
export interface ArtifactSource {
  readonly models: readonly PlanViewModel[];
  /** Told when the plan view has re-read, which is when every open document is out of date. */
  onDidChange(listener: () => void): Disposable;
}

/**
 * Why there is no artifact to show, said about the *right* thing.
 *
 * `no-plan` is reached whenever the reading carried no artifacts, and that has two very different
 * causes: the plan has not been built, or the plan view never got an answer at all. Telling an
 * assessor whose service is dead that "building a plan is a mutating operation" would send them to
 * the CLI to fix a machine problem, so the sentence follows the plan view's own state.
 */
function noPlanDetail(planState: string): string {
  if (["service-unavailable", "unsupported", "unreadable"].includes(planState)) {
    return (
      "this workspace's plan could not be read: the Plan view is in the " +
      `${JSON.stringify(planState)} state, so nothing was answered about the plan and no artifact ` +
      "can be shown. The Plan view carries what the service said, and the XAVET Assessor " +
      "Workbench output channel carries why"
    );
  }
  return (
    "this workspace's plan.show carried no artifacts, so there is no document to show. See " +
    "the Plan view for what the service said; building a plan is a mutating operation and " +
    "belongs to the CLI in M2Db"
  );
}

/** The reading for one root, or `undefined` when this window holds none. */
function modelFor(source: ArtifactSource, root: string): PlanViewModel | undefined {
  return source.models.find((model) => model.root === root);
}

/** A document that shows a state rather than an artifact. Valid JSON, like every other one. */
function stateDocument(
  state: ArtifactDocumentState,
  identity: ArtifactIdentity | null,
  planState: string,
  detail: string,
): ArtifactDocument {
  const body: Record<string, unknown> = {
    artifact: identity?.name ?? "",
    detail,
    root: identity?.root ?? "",
    state,
  };
  if (planState !== "") {
    body["plan_state"] = planState;
  }
  return {
    state,
    root: identity?.root ?? "",
    name: identity?.name ?? "",
    object: "",
    path: "",
    contentHash: "",
    text: renderJson(body),
  };
}

/**
 * The read-only artifact documents this window can show.
 *
 * Constructed over whatever the plan view has already read, so opening a document asks the service
 * nothing: the reading it projects was made when the plan panel populated, and a document that
 * re-fetched would answer a *second* `plan.show` -- a different reading, silently, behind an
 * assessor who thinks they are looking at the tree beside it.
 */
export class ArtifactDocumentProvider {
  private readonly source: ArtifactSource;
  private readonly listeners = new Set<(uri: string) => void>();
  private readonly subscription: Disposable;
  /** The URIs the last reading carried, so a reading that loses one still invalidates it. */
  private announced: readonly string[];

  constructor(source: ArtifactSource, previouslyAnnounced: readonly string[] = []) {
    this.source = source;
    // Seeded rather than started empty, from two places.
    //
    // From the source, for a provider built over a plan view that has *already* read: it would
    // otherwise have nothing to compare its first change against, and the first refresh that lost
    // an artifact would announce nothing at all. `extension.ts` constructs both in the same tick,
    // so there the reading is empty and this contributes nothing -- the tests are where a
    // populated source reaches this constructor, and the seeding is what makes them describe the
    // shipping shape rather than a shape only they can produce.
    //
    // From `previouslyAnnounced`, for the provider a **rebuild** replaces. A folder change disposes
    // the whole Workbench, this provider and its emitter with it, and builds a replacement over a
    // fresh plan view. Without the carry-over the replacement starts blank, and a URI belonging to
    // a folder the rebuild *removed* is announced by nobody, ever: the editor keeps showing that
    // artifact's first-read text beside a window that no longer holds the workspace. This is the
    // same failure the union of previous and current URIs closes on the refresh path, closed on
    // the rebuild path too.
    this.announced = [...new Set([...previouslyAnnounced, ...this.uris()])];
    // The union of the last announcement and this one, for the reason the module header states in
    // full: a reading that carries *no* artifacts -- a dead service, an unadvertised method, an
    // unreadable bundle -- would otherwise announce nothing at all, and leave an open document on
    // its first-read text beside a Plan tree showing the failure.
    this.subscription = source.onDidChange(() => {
      const current = this.uris();
      const invalidated = new Set([...this.announced, ...current]);
      this.announced = current;
      for (const uri of invalidated) {
        for (const listener of [...this.listeners]) {
          listener(uri);
        }
      }
    });
  }

  /**
   * Subscribe to "this URI's text has changed". `extension.ts` fires VS Code's `onDidChange` from it.
   *
   * Every artifact URI the current reading carries -- and every one the previous reading carried,
   * per the union rule the module header explains -- is announced, rather than only the ones that
   * happen to be open: the provider cannot see which documents the editor holds, and re-requesting
   * the text of a document nobody opened costs a string.
   */
  onDidChange(listener: (uri: string) => void): Disposable {
    this.listeners.add(listener);
    return {
      dispose: (): void => {
        this.listeners.delete(listener);
      },
    };
  }

  /** Every artifact URI this window can currently answer for, across every workspace it holds. */
  uris(): readonly string[] {
    const uris: string[] = [];
    for (const model of this.source.models) {
      const root: string | null = model.root;
      if (root === null) {
        continue;
      }
      for (const artifact of model.artifacts) {
        uris.push(artifactUri({ root, name: artifact.name }));
      }
    }
    return uris;
  }

  /**
   * The URIs this provider has announced, so the one that replaces it can carry them forward.
   *
   * Read when a rebuild disposes this provider: they are exactly the URIs an open editor may still
   * be showing, and the replacement has to be able to invalidate them even for a root it never
   * holds.
   */
  get announcedUris(): readonly string[] {
    return this.announced;
  }

  /** Stop listening to the plan view. Called when the window's view registration is disposed. */
  dispose(): void {
    this.subscription.dispose();
    this.listeners.clear();
  }

  /** The full answer for one URI: the state, the service's own fields, and the text. */
  document(uri: string): ArtifactDocument {
    const identity = parseArtifactUri(uri);
    if (identity === null) {
      return stateDocument(
        "unreadable-uri",
        null,
        "",
        `${JSON.stringify(uri)} does not name an artifact of the XAVET Assessor Workbench; ` +
          `an artifact document's URI is ${ARTIFACT_URI_SCHEME}:/<artifact>${ARTIFACT_URI_SUFFIX}` +
          `?${ROOT_PARAMETER}=<workspace root>`,
      );
    }

    const model = modelFor(this.source, identity.root);
    if (model === undefined) {
      return stateDocument(
        "no-workspace",
        identity,
        "",
        "this window holds no assessment workspace at that root, or its plan view has not read " +
          "one yet; open the folder and the Plan view, then open the artifact again",
      );
    }
    if (model.artifacts.length === 0) {
      return stateDocument("no-plan", identity, model.state, noPlanDetail(model.state));
    }

    const entry = model.artifacts.find((each) => each.name === identity.name);
    if (entry === undefined) {
      return stateDocument(
        "unknown-artifact",
        identity,
        model.state,
        "this workspace's plan carries no artifact under that name; the Plan view lists the ones " +
          `the service sent: ${model.artifacts.map((each) => each.name).join(", ")}`,
      );
    }

    return {
      state: "artifact",
      root: identity.root,
      name: entry.name,
      // Read, never derived: all three are the service's own strings, repeated.
      object: entry.object,
      path: entry.path,
      contentHash: entry.contentHash,
      text: renderJson(entry.content),
    };
  }

  /** The `TextDocumentContentProvider` half: `extension.ts` registers this against the scheme. */
  provideTextDocumentContent(uri: string): string {
    return this.document(uri).text;
  }
}
