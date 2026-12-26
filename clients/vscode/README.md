# `clients/vscode/`

The second implementation of the `xavet/1` stdio protocol — the reason it can be frozen — and the
VS Code Desktop Assessor Workbench extension built over it. The normative contract is
**`docs/assessor-workbench-protocol.md`**; the Python server side is
`tools/assessment/workbench/protocol/`; the extension is described in
**`docs/assessor-workbench-extension.md`**.

**Status: the protocol is frozen at v1, and the extension only reads.** The protocol was frozen only after
this client had driven a real `xavet-service` process end to end, which it does in `src/test/e2e/`.

## What this package is, and is not

It is one Node package holding two layers. **`src/protocol/` is headless, and nothing there imports
`vscode`** — a contract validated solely by its own author is self-consistent rather than correct, so
the point of that layer is to exercise the wire contract from a second language, against the *same*
committed fixtures, before it is frozen. Everything else is the VS Code layer: the
manifest, the Activity Bar container, the executable resolver, the service process manager, the four
read-only views, the artifact documents and the Extension Host suite.

`@types/vscode` and `@vscode/test-electron` are declared here. That is why the headless
guarantee is enforced as "no module under `src/protocol/**` imports `vscode`" rather than as "this
package declares no VS Code dependency": the second claim would be wrong.
There is a second, narrower guard of the same kind — **`src/extension.ts` is the only module
under `src/**` that imports `vscode`** — because the unit tier is plain Mocha under plain Node, where
`vscode` has no runtime at all, so anything wanting a unit test must be a pure function over an
injected port.

The extension is **read-only end to end**: protocol v1.0 exposes five read-only methods and no
mutating one, and no code path here constructs a method name outside that set.

## Layout

| Path | Holds |
| --- | --- |
| `src/extension.ts` | the extension entry point — the only module in this package that imports `vscode`: activation, port construction, registration, disposal |
| `src/activation/` | the trust decision, root resolution and workspace detection, and the composition that owns per-folder sessions |
| `src/service/` | `resolve.ts` (which executable may be spawned) and `process.ts` (spawning, owning and shutting down `xavet-service`) |
| `src/commands/` | the command table and the `xavet.state` context key |
| `src/views/` | the four pure view models, the JSON presentation serializer, and the read-only artifact documents |
| `src/protocol/` | the headless client: `framing.ts` (the NDJSON codec), `client.ts` (correlation, handshake, version and capability checks) |
| `resources/` | the Activity Bar icon the `viewsContainers` entry requires |
| `src/test/support/` | test-only helpers — source-tree location, module-specifier extraction, the pinned host version, the materialized fixture workspace, the fake editor |
| `src/test/unit/` | unit tests, the cross-language conformance cases, the manifest assertions, the source scans of the acceptance suites, and the real `extension.ts` in windows that start no process |
| `src/test/e2e/` | the headless client, the shipped view models and the real `extension.ts` over a fake editor, all against a real `xavet-service` process |
| `src/test/integration/` | the Extension Host tier: the two-phase launcher, the in-host Mocha driver, the harness and smoke suites |
| `out/` | build output; git-ignored, and what Mocha and the editor actually run |

## Commands

Run from the repository root; `--prefix` is what keeps a root-level `npm ci` — which has no lockfile
to work from — out of the picture.

```sh
npm --prefix clients/vscode ci          # install exactly the committed lockfile
npm --prefix clients/vscode run typecheck
npm --prefix clients/vscode run compile # tsc --project . , emitting out/
npm --prefix clients/vscode test        # compiles first, then runs Mocha over out/test/unit
```

**The ordinary checks are three commands, and none of them opens a window:** `typecheck`, `test` and
`test:e2e`. Together they take less than half a minute. The suite inside a real editor,
`test:extension`, runs in CI and here only on demand.

`npm test` runs `pretest` (`tsc --project .`) first, so the compiled tree can never be stale with
respect to the sources being asserted about. Each of the three suites has the same hook.

### The end-to-end suite

`npm test` is deliberately **unit only**: it needs nothing but Node, which is what keeps the
`vscode` CI job independent of the Python matrix. The end-to-end suite is a separate command,
because it drives the *installed* distribution:

```sh
python -m pip install .                       # puts `xavet` and `xavet-service` on PATH
npm --prefix clients/vscode run test:e2e
```

It resolves both executables on `PATH`, or from `XAVET_SERVICE` / `XAVET_CLI` when those name a
script outright — useful against a `pip install --target` tree, whose `bin/` is not on `PATH`:

```sh
XAVET_SERVICE=/tmp/target/bin/xavet-service XAVET_CLI=/tmp/target/bin/xavet \
  PYTHONPATH=/tmp/target npm --prefix clients/vscode run test:e2e
```

Nothing is skipped when an executable is missing — the suite fails and says what to install. A smoke
test that passed quietly on a machine with no server would be worse than no smoke test. The fixture
workspace it asserts against is **built during the run**, in a temporary directory, from inputs this
repository already tracks in `tools/assessment/fixtures/` and `reference/epb/contract/`; nothing is written into the
tracked tree.

`extension.e2e.test.ts` activates the real, compiled `extension.ts` there with no editor.
`src/test/support/fake-editor.ts` stands in for `vscode`: it holds only the members that the
extension uses, records what is registered, and decides nothing. Its header lists what it takes on
trust from VS Code.

### The Extension Host suite, on demand

The third tier runs inside a real editor. **It opens VS Code windows, twice, in front of everything
else on the screen.** So it runs in CI, on a virtual display, and refuses to start anywhere else
unless you ask for the windows:

```sh
XAVET_OPEN_VSCODE_WINDOWS=1 npm --prefix clients/vscode run test:extension
```

On Linux without a display, put `xvfb-run -a` before `npm`. With `CI` set, the variable is not needed.

It downloads **one pinned VS Code Desktop version** (`src/test/support/extension-host.ts`, kept
equal to the `@types/vscode` pin) into `.vscode-test/` and launches it twice — a trusted phase
through `runTests()` and an untrusted phase spawned directly, because `@vscode/test-electron`
appends `--disable-workspace-trust` to its own argument list and no launch argument can displace it.
Both phases must pass. It needs the installed distribution, exactly as the end-to-end suite does.

It resolves three programs the same way the end-to-end suite does, with an explicit override always
beating `PATH`. `XAVET_SERVICE` names the `xavet-service` script — which the launcher hands the
editor as its user-level `xavet.servicePath` — and `XAVET_CLI` names the `xavet` script the fixture
workspace is built with. `XAVET_PYTHON` names an interpreter that can run `-m tools...` and covers
**both** when the console scripts are absent or cannot import `tools` from the checkout; the launcher
then seeds `xavet.pythonPath` and puts the repository root on `PYTHONPATH`, which drives the third
branch of the extension's own resolution order:

```sh
XAVET_OPEN_VSCODE_WINDOWS=1 XAVET_PYTHON="$PWD/.venv/bin/python" \
  npm --prefix clients/vscode run test:extension
```

The `PYTHONPATH` in that route is the **launcher's**, not the extension's. The shipped extension adds
nothing to a service child's `PYTHONPATH` and runs it in the extension's own installation directory,
so `xavet.pythonPath` is for an interpreter whose environment already has the distribution installed
— not for a checkout that was never installed, which fails with a `ModuleNotFoundError` and exit code
1 (`docs/assessor-workbench-extension.md`, "How it finds the service"). The branch as it
actually ships, with no `PYTHONPATH` supplied by anyone, is measured by the end-to-end suite's
*the working directory a service child is started in* describe.

CI needs none of these three.

`XAVET_VSCODE_TEST_CACHE` relocates the whole download and both host profiles. VS Code's main
process opens a unix domain socket inside its user-data directory, and such a path is capped near
104 bytes, so a checkout nested deeply enough (a git worktree beneath another worktree) cannot start
the editor at all without it.

### Running the extension itself

There is no VSIX yet. Build the package and open a window with it loaded as an
extension under development:

```sh
npm --prefix clients/vscode run compile
code --extensionDevelopmentPath="$PWD/clients/vscode" /path/to/assessment-workspace
```

See `docs/assessor-workbench-extension.md` for the views, how the service is found, the
trust behaviour and the limits.

### What only a look can show

No test here judges how the extension looks, and the ordinary checks take the editor's own part on
trust. After a change to `package.json` or `src/extension.ts`, open a copy of a workspace as above and
go through this list:

1. VS Code asks whether you trust the folder. Say no. The **XAVET** icon is in the Activity Bar, its
   four views say that the folder is not trusted, and one notification says the same.
2. The Command Palette offers no `XAVET:` command.
3. Trust the folder. The four views fill without a reload, and the palette offers three commands.
4. Expand the views. The rows can be read, and the first row says what state the workspace is in.
5. Select a document in the Plan view. It opens as coloured JSON, and you cannot edit it.
6. Change the workspace with a command of `xavet`, then run `XAVET: Refresh`. The views and the open
   document change, and expanded rows stay expanded.
7. Write `"xavet.servicePath": "/nowhere"` into the `.vscode/settings.json` of the workspace. VS Code
   marks the setting as one that a workspace cannot set, and the views still work after a refresh.
8. Close the window. After a few seconds no `xavet-service` process of this window is left.

## Conventions

- **Dev dependencies are pinned to exact versions** and the lockfile is committed. Two
  implementations of one frozen contract are only evidence if both are reproducible.
- **`tsconfig.json` is strict**, including `noUncheckedIndexedAccess` and
  `exactOptionalPropertyTypes`. The client parses untrusted frames; an index that might be
  `undefined` is exactly the case the protocol has to answer for.
- **Tests read the shared fixtures under `tools/assessment/workbench/protocol/fixtures/`** rather
  than restating them. Two copies of a fixture set are two contracts.
