/**
 * Read-only artifact virtual documents (M2Db-2, Task 9).
 *
 * The plan view (Task 8) already renders every artifact's `content` tree as nodes. This task turns
 * each of them into a **document** an assessor can read, search and diff in the editor they already
 * have -- and it must do so without becoming a second implementation of anything the service owns.
 * Six properties are asserted here, and every one is a property of pure code that needs no editor:
 *
 * * **The serialization is a stated parity property, not a private choice.**
 *   `render_json` in `tools/assessment/workbench/cli/_output.py` renders `xavet --format json` as
 *   `json.dumps(payload, indent=2, sort_keys=True)`. `render.ts` reproduces that call's text --
 *   two-space indent, keys sorted by **code point**, non-ASCII escaped as `\uXXXX` -- so an assessor
 *   reading an artifact in the Workbench and an assessor reading one from the CLI are reading the
 *   same shape. The expected strings below were **measured** against CPython 3 on 2026-08-22 rather
 *   than reasoned about, because "what `json.dumps` does" is exactly the kind of claim that is
 *   almost right.
 * * **Determinism is asserted directly.** Identical trees yield identical text whatever order their
 *   keys were inserted in, and the key order is code-point order rather than JavaScript's default
 *   UTF-16 code-unit order -- a distinction with a witness, `U+FF3A` against `U+10000`, which the
 *   two orders disagree about.
 * * **The URI round-trips to an artifact identity, over every key present in `artifacts`.** The
 *   service's own name set is six today; a seventh appears in these fixtures under a name no
 *   constant in this client knows, and it must open like the other six.
 * * **The rendered text parses back to the exact `content` tree the service returned.** That is the
 *   achievable fidelity claim and the plan says so: `plan.show` carries a **parsed** tree, and the
 *   service never held the original bytes, so "exactly the bytes" is not on offer and is not
 *   claimed.
 * * **The `content_hash` is the service's, never recomputed from the rendering.** Asserted twice,
 *   as Task 7 settled: once against a fixture whose stated digest deliberately does **not** match
 *   its own content -- a client that recomputed would "correct" it -- and once as a source scan for
 *   any hashing at all.
 * * **The documents are read-only, and unreachably so.** A `TextDocumentContentProvider` is
 *   read-only by construction; the guard here is that nothing in this task reaches for the APIs
 *   that would not be (`registerFileSystemProvider`, `WorkspaceEdit`, `applyEdit`, `node:fs`), so
 *   "an assessor cannot hand-edit a normative artifact through the Workbench" is an invariant
 *   rather than an intention.
 *
 * **The fixtures are captured protocol responses**, reusing the `plan.show` capture Task 8 measured
 * on 2026-08-22 -- one copy, in `src/test/support/plan-fixture.ts`, which this suite and
 * `planView.test.ts` both import. It was two copies until they diverged; the module says so. The
 * trees are abridged to the keys these assertions read, with every name, path shape and digest the
 * service's own, verbatim.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import { JsonObject } from "../../protocol/framing";
import { ArtifactDocumentProvider, ArtifactSource } from "../../views/artifactDocuments";
import { ARTIFACT_URI_SCHEME, artifactUri, parseArtifactUri } from "../../views/artifactUri";
import { PlanViewModel, PlanViewProvider, planViewModel } from "../../views/planView";
import { renderJson } from "../../views/render";
import { moduleSpecifiers, vsCodeImports, withoutComments } from "../support/module-specifiers";
import { packageRoot } from "../support/package-tree";
import {
  PLAN_ARTIFACT_NAMES_WITH_SEVENTH,
  PLAN_CONTENTS,
  PLAN_CONTENT_HASHES,
  SEVENTH_ARTIFACT_NAME,
  planArtifact,
  planArtifacts,
  planModel,
  planNotBuilt,
  planShowData,
} from "../support/plan-fixture";
import { FakeService, failed, ok } from "../support/view-fixtures";
import { flatten } from "../support/view-nodes";

/** The root every fixture describes -- absolute and already resolved, as protocol §3.2 requires. */
const ROOT = "/srv/assessments/epb-alpha";

/** A second root, so multi-root claims are made against two workspaces rather than argued about. */
const OTHER_ROOT = "/srv/assessments/epb-beta";

/**
 * `plan.show`'s `data` as this suite reads it: the shared capture, seventh artifact included.
 *
 * The seventh is the point of this suite's own claim -- nothing here may know the number six -- so
 * unlike the plan view's suite, every fixture carries it rather than one case adding it.
 */
function planData(overrides: Record<string, unknown> = {}): JsonObject {
  return planShowData({ artifacts: artifacts(), ...overrides });
}

/** The whole `artifacts` mapping this suite builds over, the invented seventh included. */
function artifacts(): JsonObject {
  return planArtifacts(PLAN_ARTIFACT_NAMES_WITH_SEVENTH);
}

/**
 * A source whose models can be replaced, with the change announced -- what a refresh looks like.
 *
 * `PlanViewProvider` is exactly this shape: `models` is a live getter and `onDidChange` fires once
 * per refresh, so a document built over it sees the *current* reading rather than the first one.
 */
function mutableSource(...initial: readonly PlanViewModel[]): ArtifactSource & {
  replace(...models: readonly PlanViewModel[]): void;
} {
  let models: readonly PlanViewModel[] = initial;
  const listeners = new Set<() => void>();
  return {
    get models(): readonly PlanViewModel[] {
      return models;
    },
    onDidChange(listener: () => void) {
      listeners.add(listener);
      return {
        dispose(): void {
          listeners.delete(listener);
        },
      };
    },
    replace(...next: readonly PlanViewModel[]): void {
      models = next;
      for (const listener of [...listeners]) {
        listener();
      }
    },
  };
}

/** A document provider over a fixed list of plan models -- what `PlanViewProvider` presents. */
function documents(...models: readonly PlanViewModel[]): ArtifactDocumentProvider {
  return new ArtifactDocumentProvider(mutableSource(...models));
}

/** The provider a healthy single-workspace window would hold. */
function builtDocuments(): ArtifactDocumentProvider {
  return documents(planModel(ROOT, ok(planData())));
}

/**
 * The editor APIs that would make an artifact writable, and therefore must not be reached for.
 *
 * A `TextDocumentContentProvider` is read-only by construction; these four are the ways out of that
 * guarantee. `writeFile` covers both `vscode.workspace.fs.writeFile` and `node:fs`'s own.
 */
const WRITE_APIS: readonly string[] = [
  "WorkspaceEdit",
  "applyEdit",
  "registerFileSystemProvider",
  "writeFile",
];

/** One source file of this package, read from the source tree rather than from `out/`. */
function sourceOf(...segments: readonly string[]): string {
  return fs.readFileSync(path.join(packageRoot(), "src", ...segments), "utf8");
}

describe("rendering a JSON tree the way the CLI renders one", () => {
  it("indents by two and sorts keys, exactly as json.dumps(indent=2, sort_keys=True) does", () => {
    // Measured against CPython 3 on 2026-08-22, not reasoned about.
    assert.equal(
      renderJson({ b: 1, a: [1, 2], c: {}, d: [], e: null, f: true }),
      '{\n  "a": [\n    1,\n    2\n  ],\n  "b": 1,\n  "c": {},\n  "d": [],\n  "e": null,\n  "f": true\n}',
    );
  });

  it("renders empty containers and nested arrays the way the parity target does", () => {
    assert.equal(renderJson({}), "{}");
    assert.equal(renderJson([]), "[]");
    assert.equal(renderJson([[1]]), "[\n  [\n    1\n  ]\n]");
  });

  it("escapes non-ASCII, control characters and quotes as \\uXXXX, as ensure_ascii does", () => {
    // `json.dumps` defaults to `ensure_ascii=True`, so the CLI's own output escapes these. The
    // rendering here is the same call's text or it is not a parity property at all.
    assert.equal(
      renderJson({ x: "\u00fc \n \" \\ \u{1F600} \t \u0001" }),
      '{\n  "x": "\\u00fc \\n \\" \\\\ \\ud83d\\ude00 \\t \\u0001"\n}',
    );
    assert.equal(renderJson("\u007f"), '"\\u007f"');
  });

  it("sorts keys by code point rather than by UTF-16 code unit", () => {
    // The witness: Python orders U+FF3A before U+10000 (65338 < 65536), while JavaScript's default
    // string comparison orders the astral pair first (its leading unit is 0xD800). A view that
    // reached for `.sort()` and stopped there would disagree with the CLI on exactly this input.
    assert.equal(
      renderJson({ "\u{10000}": 2, "\uff3a": 1 }),
      '{\n  "\\uff3a": 1,\n  "\\ud800\\udc00": 2\n}',
    );
  });

  it("is deterministic: insertion order does not reach the text", () => {
    const forwards = { alpha: 1, beta: { gamma: [1, 2], delta: "x" } };
    const backwards = { beta: { delta: "x", gamma: [1, 2] }, alpha: 1 };

    // The literal, not `renderJson(forwards)` compared to itself -- which is true of every pure
    // function and would hold no matter what the layout turned out to be.
    assert.equal(
      renderJson(forwards),
      '{\n  "alpha": 1,\n  "beta": {\n    "delta": "x",\n    "gamma": [\n      1,\n      2\n    ]\n  }\n}',
    );
    assert.equal(renderJson(backwards), renderJson(forwards));
  });

  it("parses back to the exact tree it was handed", () => {
    for (const name of PLAN_ARTIFACT_NAMES_WITH_SEVENTH) {
      assert.deepEqual(JSON.parse(renderJson(PLAN_CONTENTS[name])), PLAN_CONTENTS[name], name);
    }
  });

  it("writes numbers the way CPython writes them, not the way JavaScript does", () => {
    // Measured side by side against CPython 3 on 2026-08-22. The two languages agree on the
    // shortest round-tripping digits and disagree on *notation*: Python goes scientific below
    // 1e-4 and pads the exponent to two signed digits, JavaScript goes scientific below 1e-6 and
    // writes the exponent bare. `JSON.stringify` alone therefore breaks the parity claim.
    const measured: ReadonlyArray<readonly [number, string]> = [
      [1, "1"],
      [-1, "-1"],
      [0.5, "0.5"],
      [1.25e-3, "0.00125"],
      [0.0001, "0.0001"],
      [1e-5, "1e-05"],
      [1.5e-5, "1.5e-05"],
      [1e-7, "1e-07"],
      [-1e-7, "-1e-07"],
      [1e-100, "1e-100"],
      [123456789012345680, "123456789012345680"],
    ];
    for (const [value, expected] of measured) {
      assert.equal(renderJson(value), expected, String(value));
    }
  });

  it("keeps every number it writes parseable back to the same value", () => {
    for (const value of [1e-5, 1e-7, 1.5e-5, 0.1, 1 / 3, -0.0001, 2 ** 53]) {
      assert.equal(JSON.parse(renderJson(value)), value, String(value));
    }
  });

  it("writes what JSON has no form for as null rather than as something that will not parse", () => {
    // CPython writes bare `NaN`/`Infinity`, which is not JSON and would not parse back; `null` is
    // the only answer that keeps the round-trip claim true, and the same goes for `undefined`,
    // which `plan.show` can produce for an artifact entry carrying no `content`.
    for (const value of [Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY, undefined]) {
      assert.equal(renderJson(value), "null", String(value));
    }
    assert.equal(renderJson({ content: undefined }), '{\n  "content": null\n}');
  });
});

describe("the artifact URI scheme", () => {
  it("round-trips every key present in artifacts, not a fixed six", () => {
    for (const name of PLAN_ARTIFACT_NAMES_WITH_SEVENTH) {
      assert.deepEqual(parseArtifactUri(artifactUri({ root: ROOT, name })), { root: ROOT, name });
    }
  });

  it("keeps two workspaces' identically named artifacts apart", () => {
    const here = artifactUri({ root: ROOT, name: "assessment_plan" });
    const there = artifactUri({ root: OTHER_ROOT, name: "assessment_plan" });

    assert.notEqual(here, there);
    assert.equal(parseArtifactUri(there)?.root, OTHER_ROOT);
  });

  it("names a .json document under this scheme, so the editor reads it as JSON", () => {
    const uri = artifactUri({ root: ROOT, name: "assessment_plan" });

    assert.ok(uri.startsWith(`${ARTIFACT_URI_SCHEME}:`), uri);
    assert.ok(uri.includes("assessment_plan.json"), uri);
  });

  it("tolerates a query the editor decoded on the way through", () => {
    // `vscode.Uri.parse`/`toString` percent-decode and re-encode as they see fit, and the pure half
    // of this client never sees which. Both forms must name the same artifact or a document opens
    // blank in the one environment no unit test runs in.
    const decoded = `${ARTIFACT_URI_SCHEME}:/assessment_plan.json?root=${ROOT}`;

    assert.deepEqual(parseArtifactUri(decoded), { root: ROOT, name: "assessment_plan" });
  });

  it("tolerates the separators the editor percent-encoded on the way through", () => {
    // Found by the Extension Host smoke test (M2Db-2, Task 10), which is the only tier that runs a
    // real `vscode.Uri`: `Uri.parse(...).toString()` re-encodes the query's *separators* --
    // `root=/srv/...` comes back as `root%3D%2Fsrv%2F...` -- while leaving the escapes that were
    // already there alone. A parser that only knew the literal `=` opened every artifact document
    // as `unreadable-uri`, and no fixture-driven test could see it.
    const encoded = `${ARTIFACT_URI_SCHEME}:/assessment_plan.json?root%3D${encodeURIComponent(ROOT)}`;

    assert.deepEqual(parseArtifactUri(encoded), { root: ROOT, name: "assessment_plan" });
    assert.deepEqual(parseArtifactUri(encoded.replace("%3D", "%3d")), {
      root: ROOT,
      name: "assessment_plan",
    });
  });

  it("refuses a URI that is not one of ours rather than guessing", () => {
    for (const uri of [
      "file:///srv/assessments/epb-alpha/assessment_plan.json",
      `${ARTIFACT_URI_SCHEME}:/assessment_plan.json`,
      `${ARTIFACT_URI_SCHEME}:/assessment_plan.txt?root=${ROOT}`,
      // No parameter at all, an empty root, and an empty name: each names no artifact, and each
      // used to be a branch nothing exercised.
      `${ARTIFACT_URI_SCHEME}:/assessment_plan.json?`,
      `${ARTIFACT_URI_SCHEME}:/assessment_plan.json?other=${ROOT}`,
      `${ARTIFACT_URI_SCHEME}:/assessment_plan.json?root=`,
      `${ARTIFACT_URI_SCHEME}:/.json?root=${ROOT}`,
      "",
    ]) {
      assert.equal(parseArtifactUri(uri), null, uri);
    }
  });

  for (const [what, root] of [
    ["an ampersand", "/srv/a&b/ws"],
    ["an equals sign", "/srv/a=b/ws"],
    ["a space", "/srv/a b/ws"],
    ["a literal percent escape", "/srv/a%26b/ws"],
    ["a question mark", "/srv/a?b/ws"],
    ["a hash", "/srv/a#b/ws"],
    ["a Windows drive and separators", "C:\\Users\\assessor\\epb alpha"],
    ["a non-ASCII character", "/srv/pr\u00fcfung/ws"],
  ] as const) {
    it(`round-trips a workspace root containing ${what}`, () => {
      // The `&` case is a fixed defect, not a hypothetical: `artifactUri` percent-encodes the root,
      // so `/srv/a&b/ws` carried a `%26` *inside* the value, and a parser that split the query on
      // `&|%26` read it as a separator and cut the root in half -- every artifact document in such
      // a workspace opened as `no-workspace`. These URIs carry one parameter; there is nothing to
      // split. Both the encoded and the editor-decoded form are checked, because the pure half of
      // this client is handed both and is never told which.
      const uri = artifactUri({ root, name: "assessment_plan" });

      assert.deepEqual(parseArtifactUri(uri), { root, name: "assessment_plan" });
      assert.deepEqual(
        parseArtifactUri(`${ARTIFACT_URI_SCHEME}:/assessment_plan.json?root%3D${encodeURIComponent(root)}`),
        { root, name: "assessment_plan" },
      );
    });
  }

  it("round-trips an artifact name that carries a character a URI would otherwise eat", () => {
    for (const name of ["a b", "a&b", "a%b", "a=b"]) {
      assert.deepEqual(parseArtifactUri(artifactUri({ root: ROOT, name })), { root: ROOT, name });
    }
  });
});

describe("opening an artifact document", () => {
  it("shows the service's content tree, rendered", () => {
    const provider = builtDocuments();

    const text = provider.provideTextDocumentContent(
      artifactUri({ root: ROOT, name: "reference_input_manifest" }),
    );

    // The literal text, measured against CPython's `json.dumps(..., indent=2, sort_keys=True)` on
    // 2026-08-22, rather than `renderJson(PLAN_CONTENTS[...])`: comparing the provider's output to a
    // second call of the same pure function is true of *any* pure function and says nothing about
    // either the layout or the artifact that was picked.
    assert.equal(text, '{\n  "payload_entries": 3,\n  "reference_id": "epb"\n}');
    assert.deepEqual(JSON.parse(text), PLAN_CONTENTS["reference_input_manifest"]);
  });

  it("opens every key present in artifacts, including one no constant here knows", () => {
    const provider = builtDocuments();

    for (const name of PLAN_ARTIFACT_NAMES_WITH_SEVENTH) {
      const document = provider.document(artifactUri({ root: ROOT, name }));

      assert.equal(document.state, "artifact", name);
      assert.deepEqual(JSON.parse(document.text), PLAN_CONTENTS[name], name);
    }
  });

  it("carries the service's object and path alongside the content", () => {
    const document = builtDocuments().document(artifactUri({ root: ROOT, name: "evidence_request" }));

    assert.equal(document.object, "evidence_request");
    assert.equal(
      document.path,
      `generated/evidence_request-${(PLAN_CONTENT_HASHES["evidence_request"] as string).slice(7)}.json`,
    );
  });

  it("reports the service's content_hash", () => {
    const document = builtDocuments().document(artifactUri({ root: ROOT, name: "control_point_list" }));

    assert.equal(document.contentHash, PLAN_CONTENT_HASHES["control_point_list"]);
  });

  it("does not recompute the content_hash from the rendered text", () => {
    // The non-vacuous half. This fixture's stated digest cannot be the digest of its own content;
    // a client that computed one would "correct" it, and this assertion would fail.
    const wrong = "sha256:" + "0".repeat(64);
    const mapping = artifacts() as Record<string, unknown>;
    mapping["assessment_plan"] = planArtifact("assessment_plan", { content_hash: wrong });
    const provider = documents(planModel(ROOT, ok(planData({ artifacts: mapping }))));

    const document = provider.document(artifactUri({ root: ROOT, name: "assessment_plan" }));

    assert.equal(document.contentHash, wrong);
    assert.deepEqual(JSON.parse(document.text), PLAN_CONTENTS["assessment_plan"]);
  });

  it("is never computed: no module in this task imports a hashing primitive or calls one", () => {
    for (const name of ["render.ts", "artifactDocuments.ts"]) {
      const source = sourceOf("views", name);

      assert.deepEqual(
        moduleSpecifiers(source).filter((specifier) => /crypto|hash/i.test(specifier)),
        [],
        `${name} imports a hashing primitive`,
      );
      assert.ok(!/\bcreateHash\s*\(/.test(source), `${name} calls createHash`);
    }
  });
});

describe("opening an artifact the window cannot show", () => {
  it("reports the plan-not-built state rather than an empty document", () => {
    const provider = documents(planModel(ROOT, failed(null, planNotBuilt())));

    const document = provider.document(artifactUri({ root: ROOT, name: "assessment_plan" }));

    assert.equal(document.state, "no-plan");
    assert.equal(document.contentHash, "");
    // Still valid JSON: the document is opened as `.json`, and a state that rendered as prose would
    // show the assessor a wall of syntax errors on top of the thing that actually went wrong.
    const parsed = JSON.parse(document.text) as Record<string, unknown>;
    assert.equal(parsed["root"], ROOT);
    assert.equal(parsed["artifact"], "assessment_plan");
    assert.equal(parsed["state"], "no-plan");
    assert.equal(parsed["plan_state"], "not-built");
    assert.match(String(parsed["detail"]), /plan/i);
  });

  it("reports a root this window does not hold", () => {
    const document = builtDocuments().document(
      artifactUri({ root: OTHER_ROOT, name: "assessment_plan" }),
    );

    assert.equal(document.state, "no-workspace");
    assert.equal(JSON.parse(document.text).root, OTHER_ROOT);
  });

  it("reports an artifact name the plan does not carry", () => {
    const document = builtDocuments().document(
      artifactUri({ root: ROOT, name: "artifact_the_service_never_sent" }),
    );

    assert.equal(document.state, "unknown-artifact");
    assert.equal(JSON.parse(document.text).artifact, "artifact_the_service_never_sent");
  });

  it("reports a URI it cannot read, rather than throwing at the editor", () => {
    const document = builtDocuments().document("file:///srv/assessments/epb-alpha/plan.json");

    assert.equal(document.state, "unreadable-uri");
    assert.equal(document.contentHash, "");
    assert.doesNotThrow(() => JSON.parse(document.text));
  });

  it("answers with no plan model at all -- a window that has read nothing yet", () => {
    const document = documents().document(artifactUri({ root: ROOT, name: "assessment_plan" }));

    assert.equal(document.state, "no-workspace");
  });

  for (const [planState, reading] of [
    [
      "service-unavailable",
      { kind: "failed" as const, method: "plan.show", message: "spawn ENOENT" },
    ],
    [
      "unsupported",
      { kind: "unsupported" as const, method: "plan.show", message: "not advertised" },
    ],
  ] as const) {
    it(`blames the machine rather than the workspace when the plan view is ${planState}`, () => {
      // `no-plan` is reached whenever the reading carried no artifacts, and "building a plan is a
      // mutating operation, use the CLI" is the wrong sentence for an assessor whose service is
      // dead: it sends them to fix an assessment when the problem is the machine.
      const provider = documents(planViewModel({ root: ROOT, show: reading }));

      const document = provider.document(artifactUri({ root: ROOT, name: "assessment_plan" }));

      assert.equal(document.state, "no-plan");
      const parsed = JSON.parse(document.text) as Record<string, unknown>;
      assert.equal(parsed["plan_state"], planState);
      assert.match(String(parsed["detail"]), /could not be read/);
      assert.ok(!/mutating operation/.test(String(parsed["detail"])), String(parsed["detail"]));
    });
  }
});

describe("the artifact documents over the live plan view", () => {
  it("reads what the plan provider read, without asking the service a second time", async () => {
    const service = new FakeService();
    service.answers.set("plan.show", ok(planData()));
    const provider = new PlanViewProvider([{ root: ROOT, service: () => service }]);
    await provider.refresh();
    const opened = new ArtifactDocumentProvider(provider);

    const document = opened.document(artifactUri({ root: ROOT, name: "operator_test_sheet" }));

    assert.equal(document.state, "artifact");
    assert.deepEqual(JSON.parse(document.text), PLAN_CONTENTS["operator_test_sheet"]);
    assert.deepEqual(service.calls, ["plan.show"]);
  });

  it("announces every artifact URI when the plan view re-reads", async () => {
    // VS Code caches a virtual document's text and re-requests it *only* when the provider says
    // that URI changed. Without this, an `xavet.refresh` left an open artifact on its first-read
    // text while the Plan tree beside it showed the new reading, with no way back short of
    // reloading the window -- and a document opened before the first read stayed `no-workspace`.
    const source = mutableSource();
    const opened = new ArtifactDocumentProvider(source);
    const announced: string[] = [];
    const subscription = opened.onDidChange((uri) => announced.push(uri));

    assert.equal(
      opened.document(artifactUri({ root: ROOT, name: "assessment_plan" })).state,
      "no-workspace",
    );

    source.replace(planModel(ROOT, ok(planData())));

    assert.deepEqual(
      announced.sort(),
      PLAN_ARTIFACT_NAMES_WITH_SEVENTH.map((name) => artifactUri({ root: ROOT, name })).sort(),
    );
    assert.equal(
      opened.document(artifactUri({ root: ROOT, name: "assessment_plan" })).state,
      "artifact",
    );

    subscription.dispose();
    source.replace(planModel(OTHER_ROOT, ok(planData())));
    assert.equal(announced.length, PLAN_ARTIFACT_NAMES_WITH_SEVENTH.length, "an unsubscribed listener was still told");
  });

  it("invalidates an open document when the new reading carries no artifact at all", () => {
    // The case the announcement matters most for, and the one announcing only the *current* URIs
    // could never reach: the service died, the method was never advertised, the bundle became
    // unreadable, or the key simply vanished. `uris()` answers `[]`, so nothing was announced, and
    // an open artifact kept its first-read text forever beside a Plan tree showing the failure --
    // with the `no-plan` explanation this module writes for exactly that case never reaching
    // anyone. The union of the last announcement and this one is what fixes it.
    const source = mutableSource(planModel(ROOT, ok(planData())));
    const opened = new ArtifactDocumentProvider(source);
    const announced: string[] = [];
    opened.onDidChange((uri) => announced.push(uri));
    const uri = artifactUri({ root: ROOT, name: "assessment_plan" });
    assert.equal(opened.document(uri).state, "artifact");

    source.replace(
      planViewModel({
        root: ROOT,
        show: { kind: "failed", method: "plan.show", message: "spawn ENOENT" },
      }),
    );

    assert.ok(
      announced.includes(uri),
      `the document was never invalidated: ${JSON.stringify(announced)}`,
    );
    const document = opened.document(uri);
    assert.equal(document.state, "no-plan");
    assert.equal(JSON.parse(document.text).plan_state, "service-unavailable");
  });

  it("invalidates an artifact the new reading dropped, and announces the ones it gained", () => {
    // A key that vanished is not a failure of the service: a later plan can carry a different set.
    // The dropped one is still an open document showing content nothing answers for any more.
    const source = mutableSource(planModel(ROOT, ok(planData())));
    const opened = new ArtifactDocumentProvider(source);
    const announced: string[] = [];
    opened.onDidChange((uri) => announced.push(uri));
    const dropped = artifactUri({ root: ROOT, name: SEVENTH_ARTIFACT_NAME });
    const kept = artifactUri({ root: ROOT, name: "assessment_plan" });

    source.replace(
      planModel(
        ROOT,
        ok(
          planData({
            artifacts: Object.fromEntries(
              Object.entries(artifacts()).filter(([name]) => name !== SEVENTH_ARTIFACT_NAME),
            ),
          }),
        ),
      ),
    );

    assert.ok(announced.includes(dropped), "the dropped artifact was never invalidated");
    assert.ok(announced.includes(kept), "the surviving artifact was never invalidated");
    assert.equal(opened.document(dropped).state, "unknown-artifact");
  });

  it("stops listening to the plan view when the window's views are disposed", () => {
    const source = mutableSource();
    const opened = new ArtifactDocumentProvider(source);
    const announced: string[] = [];
    opened.onDidChange((uri) => announced.push(uri));

    opened.dispose();
    source.replace(planModel(ROOT, ok(planData())));

    assert.deepEqual(announced, []);
  });

  it("invalidates an artifact whose folder a rebuild removed, through the provider replacing it", () => {
    // A folder change does not restart the extension host: it disposes the whole Workbench -- this
    // provider and its `EventEmitter` with it -- and builds a replacement over a *fresh* plan view.
    // The replacement used to start with nothing announced, so a URI belonging to the folder the
    // rebuild **removed** was announced by nobody, ever: no later reading carries it, and the
    // editor kept showing that artifact's first-read text beside a window that no longer holds the
    // workspace. This is the same failure the union of previous and current URIs closes on the
    // refresh path; the carry-over closes it on the rebuild path.
    const before = mutableSource(planModel(ROOT, ok(planData())), planModel(OTHER_ROOT, ok(planData())));
    const outgoing = new ArtifactDocumentProvider(before);
    const removed = artifactUri({ root: OTHER_ROOT, name: "assessment_plan" });
    assert.ok(outgoing.announcedUris.includes(removed), "the outgoing window never held it");
    outgoing.dispose();

    // The rebuild: a new plan view over the folders the window still holds, and a new provider
    // seeded with what the outgoing one had announced.
    const after = mutableSource();
    const incoming = new ArtifactDocumentProvider(after, outgoing.announcedUris);
    const announced: string[] = [];
    incoming.onDidChange((uri) => announced.push(uri));

    after.replace(planModel(ROOT, ok(planData())));

    assert.ok(
      announced.includes(removed),
      `the removed folder's artifact was never invalidated: ${JSON.stringify(announced)}`,
    );
    assert.equal(incoming.document(removed).state, "no-workspace");
  });

  it("is handed the outgoing provider's announcements by extension.ts, once per activation", () => {
    // The carry-over only survives a rebuild if the closure holding it does. `registerViews` is
    // therefore called once per *activation* and its result reused by every build; calling it
    // inside `build()` would reset the carry-over on exactly the event it exists for.
    const source = withoutComments(sourceOf("extension.ts"));

    assert.match(
      source,
      /new ArtifactDocumentProvider\(\s*plan\s*,\s*announcedArtifacts\s*\)/,
      "extension.ts builds the artifact documents without the outgoing window's announcements",
    );
    assert.match(
      source,
      /announcedArtifacts = artifacts\.announcedUris/,
      "extension.ts never reads what the outgoing provider announced",
    );
    assert.equal(
      source.match(/registerViews\(notify, refreshers\)/g)?.length,
      1,
      "registerViews is built more than once, so the carry-over resets on every rebuild",
    );
  });

  it("gives every artifact node an openable URI, so the tree is the way in", async () => {
    const service = new FakeService();
    service.answers.set("plan.show", ok(planData()));
    const provider = new PlanViewProvider([{ root: ROOT, service: () => service }]);
    await provider.refresh();

    const openable = flatten(provider.models[0]?.nodes ?? []).filter((node) => node.open !== undefined);

    assert.deepEqual(
      openable.map((node) => node.label).sort(),
      [...PLAN_ARTIFACT_NAMES_WITH_SEVENTH].sort(),
      "the openable nodes are exactly the artifacts the service sent",
    );
    for (const node of openable) {
      assert.deepEqual(parseArtifactUri(String(node.open)), { root: ROOT, name: node.label });
    }
  });
});

describe("the artifact documents are read-only", () => {
  it("exposes reading, subscribing and teardown -- and nothing that writes", () => {
    // The list is exhaustive on purpose: a method appearing on this prototype without appearing
    // here is the way an artifact document would stop being read-only. `onDidChange`, `uris`,
    // `announcedUris` and `dispose` are the invalidation half (the editor caches a virtual
    // document's text and re-requests it only when the provider announces the URI changed); none of
    // them can write.
    const provider = builtDocuments();

    const surface = Object.getOwnPropertyNames(ArtifactDocumentProvider.prototype).filter(
      (name) => name !== "constructor",
    );

    assert.deepEqual(surface.sort(), [
      "announcedUris",
      "dispose",
      "document",
      "onDidChange",
      "provideTextDocumentContent",
      "uris",
    ]);
    assert.equal(typeof provider.provideTextDocumentContent, "function");
  });

  it("reaches for no API that could write, in either module", () => {
    // Comment-stripped, on Task 7's precedent: explaining why a read-only view reaches for no
    // `WorkspaceEdit` must not be the thing that trips the scan looking for one.
    for (const name of ["render.ts", "artifactDocuments.ts"]) {
      const source = sourceOf("views", name);

      assert.deepEqual(
        moduleSpecifiers(source).filter((specifier) => /(^|:)fs(\/|$)/.test(specifier)),
        [],
        `${name} imports a filesystem module`,
      );
      for (const forbidden of WRITE_APIS) {
        assert.ok(!withoutComments(source).includes(forbidden), `${name} names ${forbidden}`);
      }
    }
  });

  it("is registered by extension.ts as a content provider, never as a file system", () => {
    const source = withoutComments(sourceOf("extension.ts"));

    assert.match(source, /\bArtifactDocumentProvider\b/);
    assert.match(source, /\bARTIFACT_URI_SCHEME\b/);
    assert.match(source, /registerTextDocumentContentProvider\s*\(/);
    assert.ok(
      !source.includes(`"${ARTIFACT_URI_SCHEME}"`),
      "extension.ts names the scheme literally instead of importing it",
    );
    for (const forbidden of WRITE_APIS) {
      assert.ok(!source.includes(forbidden), `extension.ts names ${forbidden}`);
    }
  });

  it("keeps both modules loadable in a tier where the editor API does not exist", () => {
    for (const name of ["render.ts", "artifactDocuments.ts"]) {
      assert.deepEqual(vsCodeImports(sourceOf("views", name)), [], name);
    }
  });
});
