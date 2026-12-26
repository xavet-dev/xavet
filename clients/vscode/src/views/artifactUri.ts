/**
 * The URI that names one read-only artifact document (M2Db-2, Task 9).
 *
 * A module of its own for one structural reason: `views/planView.ts` builds these URIs to give its
 * artifact nodes something to open, and `views/artifactDocuments.ts` reads them to answer for a
 * document *built over the plan view's reading*. With the pair living in `artifactDocuments.ts`
 * those two modules imported each other, and the cycle was paid for with a set of mirror interfaces
 * duplicating `PlanArtifact` and `PlanViewModel` field for field -- two shapes that could drift
 * apart silently. Four functions in a leaf module cost less and cannot drift at all.
 *
 * The form is `xavet-artifact:/<name>.json?root=<absolute root>`:
 *
 * * the last path segment ends in `.json`, so the editor picks JSON highlighting and the tab reads
 *   `assessment_plan.json` rather than an opaque identifier;
 * * the workspace root travels in the query, percent-encoded, so a multi-root window's two
 *   `assessment_plan`s are two documents rather than one that shadows the other -- and so the root
 *   survives Windows separators and any character a path may carry;
 * * {@link parseArtifactUri} tolerates a **decoded** query *and* one whose separators the editor
 *   percent-encoded, because `vscode.Uri.parse` and `Uri.toString()` decode and re-encode as they
 *   see fit and the pure half of this client never learns which form it was handed. The real host
 *   round-trip is `?root=/srv/x` -> `?root%3D%2Fsrv%2Fx`, which the Extension Host smoke test
 *   (M2Db-2, Task 10) caught and no fixture-driven test could.
 *
 * Pure: no `vscode`, no filesystem.
 */

/** The URI scheme these documents live under. Registered by `extension.ts`, never spelled twice. */
export const ARTIFACT_URI_SCHEME = "xavet-artifact";

/** The suffix every artifact document's path carries, so the editor reads it as JSON. */
export const ARTIFACT_URI_SUFFIX = ".json";

/** The query parameter carrying the workspace root. */
export const ROOT_PARAMETER = "root";

/** Which artifact, in which workspace. The whole of a document's identity. */
export interface ArtifactIdentity {
  /** The absolute, already-resolved workspace root -- protocol §3.2's client obligation. */
  readonly root: string;
  /** The key `plan.show`'s `artifacts` mapping carried this entry under. */
  readonly name: string;
}

/** The URI naming one artifact document. */
export function artifactUri(identity: ArtifactIdentity): string {
  const name = encodeURIComponent(identity.name);
  const root = encodeURIComponent(identity.root);
  return `${ARTIFACT_URI_SCHEME}:/${name}${ARTIFACT_URI_SUFFIX}?${ROOT_PARAMETER}=${root}`;
}

/**
 * The identity a URI names, or `null` when it names none.
 *
 * `null` rather than a throw: a content provider is called by the editor with whatever URI a user,
 * a restored session or another extension produced, and an exception there is a broken editor
 * rather than a reported state.
 */
export function parseArtifactUri(uri: string): ArtifactIdentity | null {
  const prefix = `${ARTIFACT_URI_SCHEME}:`;
  if (!uri.startsWith(prefix)) {
    return null;
  }
  const rest = uri.slice(prefix.length);
  const separator = rest.indexOf("?");
  if (separator < 0) {
    return null;
  }
  const segment = rest.slice(0, separator).replace(/^\/+/, "");
  if (!segment.endsWith(ARTIFACT_URI_SUFFIX)) {
    return null;
  }
  const name = decodeOrKeep(segment.slice(0, segment.length - ARTIFACT_URI_SUFFIX.length));
  const root = rootParameter(rest.slice(separator + 1));
  if (name === "" || root === null || root === "") {
    return null;
  }
  return { root, name };
}

/**
 * The `root` parameter's value, decoded, or `null` when the query carries none.
 *
 * The whole query is matched, rather than split on a separator first, and that is the fix for a
 * real defect: {@link artifactUri} percent-encodes the root, so a workspace path containing `&`
 * carries a `%26` *inside* the value, and splitting on `&|%26` cut every such root in half --
 * `/tmp/a&b/ws` parsed back as `/tmp/a`, and every artifact document in that workspace opened as
 * `no-workspace`. These URIs carry exactly one parameter, so there is nothing to split.
 *
 * The separator is matched in its literal and its percent-encoded form, because the editor produces
 * both and this tier is never told which. `vscode.Uri.parse(...).toString()` re-encodes a query's
 * *separators* -- `?root=/srv/x` comes back as `?root%3D%2Fsrv%2Fx` -- while leaving escapes that
 * were already in it alone. Matching only the literal `=` opened every artifact document as
 * `unreadable-uri` inside a real host, and no fixture-driven test could see it; the Extension Host
 * smoke test (M2Db-2, Task 10) is what found it.
 */
function rootParameter(query: string): string | null {
  // Built from the constant rather than written out, so the parameter's name keeps one home.
  const marker = new RegExp(`^${ROOT_PARAMETER}(?:=|%3d)([\\s\\S]*)$`, "i");
  const found = marker.exec(query);
  return found === null ? null : decodeOrKeep(found[1] ?? "");
}

/**
 * `decodeURIComponent`, or the text unchanged when it is not percent-encoded.
 *
 * The editor hands this module both forms -- `Uri.parse` decodes, `Uri.toString()` re-encodes --
 * and a stray `%` in an artifact name would otherwise throw a `URIError` out of a content provider.
 */
function decodeOrKeep(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}
