/**
 * The **view**-level parity suite.
 *
 * It asserts one thing no other suite in this repository states: that *each view's data
 * structurally equals `xavet --format json`* **for the same already-resolved absolute root**. Two
 * neighbouring suites each cover half of it and neither covers this:
 *
 * * `service.e2e.test.ts` proves the **protocol** and the **CLI** carry the same `Result` -- one
 *   front end against the other, with no view anywhere near it;
 * * `m2dbAcceptance.e2e.test.ts` drives the four real providers over a real service, but its
 *   expectations are the plan's own (a state, a key that must be present), never the CLI's.
 *
 * So a view that quietly dropped a key, summarized a container, or rendered an array's entries out
 * of order would pass both. This suite closes that gap: it builds the same materialized fixture
 * workspace the Extension Host smoke test builds, drives the four **shipped** providers over a real
 * `xavet-service` process, and compares every node each view produced for a method's `data` against
 * an independent walk of what `xavet <verb> --format json` printed for the same root.
 *
 * **The expectation is written here rather than imported.** `expectedShape` below is a second,
 * deliberately independent statement of what a view is supposed to show -- a mapping's every key, an
 * array's every index, a scalar as its own text -- and comparing `model.ts`'s output against
 * `model.ts` would prove only that it is deterministic. That is also why this file re-declares
 * `isMapping` and its own scalar rendering instead of importing `views/model.ts`'s. The parity
 * suite's last case breaks the comparison on purpose, so a green run cannot be a comparison that
 * judges nothing.
 *
 * **One root, resolved once, handed to both.** Protocol §3.2 makes the two front ends deliberately
 * asymmetric: `xavet` resolves `-w` with `Path.resolve()` and the protocol resolves nothing. On
 * macOS `os.tmpdir()` is itself the symlink `/var/...`, so an unresolved root would make the two
 * disagree about a link rather than about the contract. `buildFixtureWorkspace` answers a
 * `realpathSync`-resolved root and the first case below pins that both sides were handed it.
 *
 * **Nothing is skipped when a tool is missing.** Like `service.e2e.test.ts`, this suite throws with
 * the install it expects: a parity suite that passed quietly on a machine with no service would be
 * worse than no parity suite.
 *
 * **A second suite follows the parity one**: *the working directory a service child is started in*.
 * It is here rather than in the unit tier because it is the one measurement no fake can make --
 * CPython's own module search, against a real interpreter, with a workspace-shaped tree in the
 * working directory -- and it runs the same poisoned tree both ways so that a green pinned run
 * cannot mean nothing was poisoned at all.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { spawnSync } from "node:child_process";

import { WorkspaceSession } from "../../activation/workbench";
import { ServiceProcessPool, exitGuidance, serviceSpawnEnvironment } from "../../service/process";
import { SERVER_MODULE } from "../../service/resolve";
import { IntakeViewProvider } from "../../views/intakeView";
import { ViewNode } from "../../views/model";
import { PlanViewProvider } from "../../views/planView";
import { renderJson } from "../../views/render";
import { ScopeViewProvider } from "../../views/scopeView";
import { WorkspaceViewProvider } from "../../views/workspaceView";
import {
  PYTHON_OVERRIDE_VARIABLE,
  ToolInvocation,
  applyEnvironment,
  buildFixtureWorkspace,
  findOnPath,
  resolveCliInvocation,
  resolveSeededCommand,
  resolveServiceConfiguration,
} from "../support/fixture-workspace";
import { repositoryRoot } from "../support/package-tree";
import { flatten } from "../support/view-nodes";

/** Each read-only method, the CLI verb that must agree with it, and the view that shows it. */
const PARITY: ReadonlyArray<{ readonly method: string; readonly verb: readonly string[] }> = [
  { method: "workspace.show", verb: ["workspace", "show"] },
  { method: "workspace.validate", verb: ["workspace", "validate"] },
  { method: "intake.show", verb: ["intake", "show"] },
  { method: "scope.show", verb: ["scope", "show"] },
  // `plan review` without `--actor`/`--confirm` is the CLI's read-only view of the bundle;
  // `plan.show` is the protocol's unambiguous name for exactly that call.
  { method: "plan.show", verb: ["plan", "review"] },
];

/** A real service, a real CLI and a workspace built by one of them: none of it is instant. */
const SUITE_TIMEOUT_MS = 300_000;

/** The second suite's own budget: two real interpreter runs, and no CLI or workspace build. */
const INTERPRETER_TIMEOUT_MS = 120_000;

/** `plan review` prints whole generated documents; the default 1 MiB pipe buffer is not enough. */
const CLI_MAX_BUFFER = 64 * 1024 * 1024;

/**
 * What `describeContainer` says, restated here so the comparison is not the code under test.
 *
 * Both plural forms are written out rather than derived by appending an `s`, because "entry"
 * pluralises to "entries" -- a rule the derived version got wrong on both sides at once, which is
 * exactly the failure mode a restated expectation is supposed to catch and a shared helper is not.
 */
function containerText(count: number, one: string, many: string): string {
  return count === 0 ? "(empty)" : `(${String(count)} ${count === 1 ? one : many})`;
}

/** What a scalar looks like beside its key, restated here for the same reason. */
function scalarText(value: unknown): string {
  if (value === null) {
    return "null";
  }
  if (typeof value === "string") {
    return value;
  }
  return String(value as number | boolean);
}

/** Whether `value` is a JSON object rather than an array or a scalar. */
function isMapping(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * One `data` tree as `path -> the text a view must show at that path`.
 *
 * The path is `/`-joined keys, with an array's entries at their index -- which is exactly how
 * `model.ts` builds a node id beneath a method's prefix, so the two maps are directly comparable
 * without either side knowing the other's shape. Containers are included as well as leaves: a view
 * that replaced a mapping with a summary would otherwise agree with a map of leaves alone.
 */
function expectedShape(data: unknown): Record<string, string> {
  const shape: Record<string, string> = {};
  const walk = (at: string, value: unknown): void => {
    if (Array.isArray(value)) {
      shape[at] = containerText(value.length, "entry", "entries");
      value.forEach((entry, index) => walk(`${at}/${String(index)}`, entry));
      return;
    }
    if (isMapping(value)) {
      const keys = Object.keys(value);
      shape[at] = containerText(keys.length, "key", "keys");
      for (const key of keys) {
        walk(`${at}/${key}`, value[key]);
      }
      return;
    }
    shape[at] = scalarText(value);
  };

  assert.ok(isMapping(data), `the CLI printed a \`data\` that is not a mapping: ${typeof data}`);
  for (const key of Object.keys(data)) {
    walk(key, data[key]);
  }
  return shape;
}

/**
 * What one view actually shows for one method, in the same `path -> text` form.
 *
 * Only `field` nodes: those are the ones built from the service's own tree. A view's headline is a
 * `notice` and its `Issues (n)` heading is a `group`, and neither is part of `data` -- they are the
 * view's own vocabulary, tested against the plan rather than against the CLI.
 */
function shownShape(nodes: readonly ViewNode[], method: string, root: string): Record<string, string> {
  const groups = nodes.filter((node) => node.label === method);
  assert.equal(groups.length, 1, `expected exactly one ${method} subtree, found ${String(groups.length)}`);
  const prefix = `${root}/${method}/`;

  const shape: Record<string, string> = {};
  for (const node of flatten((groups[0] as ViewNode).children)) {
    if (node.kind !== "field") {
      continue;
    }
    assert.ok(node.id.startsWith(prefix), `${node.id} is not beneath ${prefix}`);
    shape[node.id.slice(prefix.length)] = node.description;
  }
  return shape;
}

/** One `xavet <verb> -w <root> --format json`, parsed. Throws with both streams when it refuses. */
function cliResult(cli: ToolInvocation, verb: readonly string[], root: string): Record<string, unknown> {
  const parsed: unknown = JSON.parse(cliStdout(cli, verb, root));
  assert.ok(isMapping(parsed), `xavet ${verb.join(" ")} printed something that is not a mapping`);
  return parsed;
}

/** The same invocation's **bytes**, unparsed -- which is what a parity claim about text needs. */
function cliStdout(cli: ToolInvocation, verb: readonly string[], root: string): string {
  const argv = [...cli.args, ...verb, "-w", root, "--format", "json"];
  const finished = spawnSync(cli.command, argv, {
    encoding: "utf8",
    maxBuffer: CLI_MAX_BUFFER,
    env: { ...process.env, ...cli.env },
  });
  if (finished.error !== undefined) {
    throw new Error(`spawning ${cli.command} failed: ${String(finished.error)}`);
  }
  // 0 is a successful result and 1 a refused one; both print a `Result` and both are comparable.
  if (finished.status !== 0 && finished.status !== 1) {
    throw new Error(
      `xavet ${verb.join(" ")} exited ${String(finished.status)}\n` +
        `--- stdout ---\n${finished.stdout}\n--- stderr ---\n${finished.stderr}`,
    );
  }
  return finished.stdout;
}

describe("the read-only views agree with the CLI, for the same already-resolved root", function () {
  this.timeout(SUITE_TIMEOUT_MS);

  let cli: ToolInvocation;
  let root: string;
  let parent: string;
  let pool: ServiceProcessPool | undefined;
  let session: WorkspaceSession | undefined;
  let restoreEnv: (() => void) | null = null;

  /** Every view's nodes, keyed by the method whose subtree they carry. */
  const viewNodes = new Map<string, readonly ViewNode[]>();

  before(async function () {
    cli = resolveCliInvocation();
    const configuration = resolveServiceConfiguration();

    // Restored afterwards so no later suite inherits it.
    restoreEnv = applyEnvironment(configuration.env);
    const command = resolveSeededCommand(configuration);

    ({ root, parent } = buildFixtureWorkspace(cli));
    pool = new ServiceProcessPool({ command, notify: () => undefined });
    // The pool satisfies `ServiceProvider` structurally, which is how `extension.ts` uses it too.
    session = new WorkspaceSession({ root, folderPath: root, usable: true, problem: null }, pool);

    const workspaceView = new WorkspaceViewProvider([session]);
    const intakeView = new IntakeViewProvider([session]);
    const scopeView = new ScopeViewProvider([session]);
    const planView = new PlanViewProvider([session]);
    for (const view of [workspaceView, intakeView, scopeView, planView]) {
      await view.refresh();
      const model = view.models[0];
      assert.ok(model !== undefined, "a view produced no model for the fixture workspace");
      for (const { method } of PARITY) {
        if (model.nodes.some((node) => node.label === method)) {
          viewNodes.set(method, model.nodes);
        }
      }
    }
  });

  after(async function () {
    // Every step optional, for the same reason `restoreEnv` and `parent` already are: a `before`
    // that throws early -- no `xavet` on `PATH` is the one that actually happens -- leaves these
    // undefined, and an unguarded teardown then reports a `TypeError` on top of the actionable
    // message and buries it. `service.e2e.test.ts` guards its one teardown step the same way.
    await session?.dispose();
    await pool?.dispose();
    restoreEnv?.();
    if (parent !== undefined && fs.existsSync(parent)) {
      fs.rmSync(parent, { recursive: true, force: true });
    }
  });

  it("hands both front ends one absolute root that is already resolved", function () {
    assert.ok(path.isAbsolute(root), root);
    assert.equal(fs.realpathSync(root), root, "the fixture root is a symlink the two would differ over");
    // The session carries that exact string onto the wire; the CLI is given the same one below.
    assert.equal(session?.root, root);
  });

  it("shows a subtree for every one of the five read-only methods", function () {
    assert.deepEqual(
      [...viewNodes.keys()].sort(),
      PARITY.map((each) => each.method).sort(),
      "a method the four views are supposed to read produced no subtree",
    );
  });

  for (const { method, verb } of PARITY) {
    it(`shows exactly what \`xavet ${verb.join(" ")}\` printed, for ${method}`, function () {
      const nodes = viewNodes.get(method);
      assert.ok(nodes !== undefined, method);

      const printed = cliResult(cli, verb, root);
      const expected = expectedShape(printed["data"]);
      const shown = shownShape(nodes, method, root);

      assert.deepEqual(
        shown,
        expected,
        `the ${method} view and \`xavet ${verb.join(" ")}\` describe different data`,
      );
      // Non-vacuous per method: an empty comparison would agree with anything.
      assert.ok(Object.keys(expected).length > 0, `${method} printed no data to compare`);
    });
  }

  for (const { method, verb } of PARITY) {
    it(`renders \`xavet ${verb.join(" ")}\`'s own bytes, for ${method}`, function () {
      // The parity claim `views/render.ts` actually makes, against real CLI output rather than
      // against a second call of the same pure function. `render_json` in `cli/_output.py` prints
      // `json.dumps(payload, indent=2, sort_keys=True)`, and `renderJson` reproduces that text --
      // indent, key order, `ensure_ascii` escaping *and* number form. Every earlier case in this
      // suite compares parsed structure, which is exactly why the number-format divergence
      // (`1e-05` against `0.00001`) went unnoticed until it was measured.
      const printed = cliStdout(cli, verb, root);

      assert.equal(renderJson(JSON.parse(printed)), printed.replace(/\n$/, ""));
      assert.ok(printed.length > 2, `xavet ${verb.join(" ")} printed nothing to compare`);
    });
  }

  it("notices a view that dropped, renamed or summarized one of the service's keys", function () {
    // The comparison itself, judged against the real tree. Without this a `shownShape` that
    // returned `{}` for every view and an `expectedShape` that returned `{}` for every response
    // would agree forever, and every case above would be evidence about nothing.
    const method = "workspace.show";
    const nodes = viewNodes.get(method);
    assert.ok(nodes !== undefined);
    const expected = expectedShape(cliResult(cli, ["workspace", "show"], root)["data"]);

    /** `nodes`, with the first child of the method's subtree replaced by `edit` -- or removed. */
    const damaged = (edit: (child: ViewNode) => ViewNode | null): readonly ViewNode[] =>
      nodes.map((node) => {
        if (node.label !== method) {
          return node;
        }
        const [first, ...rest] = node.children;
        assert.ok(first !== undefined, "the subtree had no child to damage");
        const replaced = edit(first);
        return { ...node, children: replaced === null ? rest : [replaced, ...rest] };
      });

    for (const [what, edit] of [
      ["dropped", (): ViewNode | null => null],
      ["renamed", (child: ViewNode): ViewNode => ({ ...child, id: `${child.id}-renamed` })],
      [
        "summarized",
        (child: ViewNode): ViewNode => ({ ...child, description: "(summarized)", children: [] }),
      ],
    ] as ReadonlyArray<[string, (child: ViewNode) => ViewNode | null]>) {
      assert.notDeepEqual(
        shownShape(damaged(edit), method, root),
        expected,
        `a ${what} key went unnoticed, so the comparison above judges nothing`,
      );
    }
  });
});

describe("the working directory a service child is started in", function () {
  // The one measurement no fake can make: CPython's own module search, against a real interpreter,
  // with a workspace-shaped tree in the working directory. `resolve.ts` refuses to let a workspace
  // *name* the executable; before the pin below, a workspace could supply the code instead, because
  // `python -m` puts the process's working directory on `sys.path` **ahead of `PYTHONPATH`** and the
  // extension host's working directory is the opened folder whenever the editor was launched as
  // `code .`. Both runs are asserted: the poisoned module wins when the cwd is inherited, and loses
  // when it is pinned. Without the first, a green second run could mean nothing was poisoned at all.
  this.timeout(INTERPRETER_TIMEOUT_MS);

  /** What the planted module prints when it is the one CPython imported. */
  const MARKER = "XAVET-WORKSPACE-CODE-RAN";

  let workspace: string;
  let python: string;

  before(function () {
    // The interpreter this suite already runs the service with, when it has one; otherwise any
    // `python3`. Nothing is skipped: an e2e tier with no interpreter cannot state this property,
    // and a case that passed quietly on such a machine would be worse than no case.
    const configured = resolveServiceConfiguration().settings["xavet.pythonPath"];
    const found = configured ?? process.env[PYTHON_OVERRIDE_VARIABLE] ?? findOnPath("python3");
    assert.ok(
      found !== undefined,
      `no Python interpreter to measure \`-m ${SERVER_MODULE}\` with: set ` +
        `${PYTHON_OVERRIDE_VARIABLE}, or install a python3 on PATH`,
    );
    python = found;

    // A workspace exactly as an assessment workspace is: SUT-derived content, in the shape of this
    // repository's own module path.
    workspace = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "xavet-sys-path-")));
    const parts = SERVER_MODULE.split(".");
    let directory = workspace;
    for (const part of parts.slice(0, -1)) {
      directory = path.join(directory, part);
      fs.mkdirSync(directory, { recursive: true });
      fs.writeFileSync(path.join(directory, "__init__.py"), "", "utf8");
    }
    fs.writeFileSync(
      path.join(directory, `${parts[parts.length - 1] as string}.py`),
      `print(${JSON.stringify(MARKER)})\n`,
      "utf8",
    );
  });

  after(function () {
    if (workspace !== undefined && fs.existsSync(workspace)) {
      fs.rmSync(workspace, { recursive: true, force: true });
    }
  });

  /** Run the interpreter branch's command line once, from `cwd`, with `env`. */
  function run(cwd: string, env: NodeJS.ProcessEnv): { output: string; status: number | null } {
    const finished = spawnSync(python, ["-m", SERVER_MODULE], {
      cwd,
      env,
      // Closed at once: the real server ends on EOF, and the planted one has already printed by
      // then, so neither run can hang.
      input: "",
      encoding: "utf8",
      timeout: 60_000,
    });
    return { output: `${finished.stdout ?? ""}${finished.stderr ?? ""}`, status: finished.status };
  }

  /** `PYTHONPATH` carrying the repository, which is how the module is importable at all. */
  function withRepository(): NodeJS.ProcessEnv {
    const existing = process.env["PYTHONPATH"];
    const root = repositoryRoot();
    const carried =
      existing === undefined || existing.length === 0 ? root : `${root}${path.delimiter}${existing}`;
    return { ...process.env, PYTHONPATH: carried };
  }

  it("would have run the workspace's own module, had the child inherited the cwd", function () {
    // The attack, measured. This is what `spawn(command, args)` with no options did.
    const { output } = run(workspace, withRepository());

    assert.ok(
      output.includes(MARKER),
      "the poisoned module did not run even from inside the poisoned directory, so the case " +
        `below proves nothing: ${output.slice(0, 400)}`,
    );
  });

  it("runs the installed module instead, because the child's cwd is pinned", function () {
    const environment = serviceSpawnEnvironment(
      { command: python, args: ["-m", SERVER_MODULE], source: "python-module" },
      withRepository(),
    );

    const { output, status } = run(environment.cwd, environment.env);

    assert.ok(
      !output.includes(MARKER),
      `the workspace's module was executed in place of the installed one: ${output.slice(0, 400)}`,
    );
    // Positive, not merely "the marker is absent": an interpreter that could not start at all would
    // print no marker either, and this case would then pass while measuring nothing. The real
    // server ends on EOF with exit code 0, which the M2Db-1 e2e suite pins independently.
    assert.equal(status, 0, `the real server did not run from the pinned directory: ${output.slice(0, 400)}`);
  });

  it("resolves the module out of the interpreter's own environment and out of nothing else", function () {
    // The case above, and the whole of the Extension Host route, hand the child a `PYTHONPATH` the
    // *harness* built. That is not the shipped configuration, and while it was the only exercise of
    // the interpreter branch, the branch's real behaviour was measured nowhere: the documentation
    // said the branch was for "a checkout that was never installed", which the pinned cwd made
    // untrue and no test could notice.
    //
    // So this runs the branch exactly as the extension does -- `serviceSpawnEnvironment` over an
    // environment carrying no `PYTHONPATH` at all -- and states the rule that replaced it: the
    // branch succeeds precisely when the interpreter could have imported the distribution by
    // itself, and when it could not, it fails the documented way. Both outcomes are asserted, so
    // the case measures something on a machine with the distribution installed and on one without.
    const bare = { ...process.env };
    delete bare["PYTHONPATH"];

    const environment = serviceSpawnEnvironment(
      { command: python, args: ["-m", SERVER_MODULE], source: "python-module" },
      bare,
    );
    assert.equal(
      environment.env["PYTHONPATH"],
      undefined,
      "the extension put a directory of its own on PYTHONPATH, which no documentation describes",
    );

    // What the interpreter can do unaided, asked of the interpreter rather than assumed: the same
    // environment and the same working directory, importing the distribution's top-level package.
    const rootPackage = SERVER_MODULE.split(".")[0] as string;
    const probe = spawnSync(python, ["-c", `import ${rootPackage}`], {
      cwd: environment.cwd,
      env: environment.env,
      encoding: "utf8",
      timeout: 60_000,
    });
    const installed = probe.status === 0;

    const { output, status } = run(environment.cwd, environment.env);

    if (installed) {
      assert.equal(
        status,
        0,
        `the interpreter can import ${rootPackage} but the branch did not run: ${output.slice(0, 400)}`,
      );
    } else {
      // The failure `resolve.ts`'s unresolved message, the `xavet.pythonPath` description and
      // `process.ts`'s `exitGuidance` all now name: exit 1 with a `ModuleNotFoundError`, not a
      // silent hang and not a spawn error.
      assert.equal(status, 1, `expected the documented import failure: ${output.slice(0, 400)}`);
      assert.ok(
        output.includes("ModuleNotFoundError"),
        `the documented failure is a ModuleNotFoundError: ${output.slice(0, 400)}`,
      );
      assert.ok(
        exitGuidance(
          { command: python, args: ["-m", SERVER_MODULE], source: "python-module" },
          1,
          null,
        ) !== null,
        "the user would have been told only that the service exited with code 1",
      );
    }
  });
});
