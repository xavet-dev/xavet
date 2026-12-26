/**
 * Resolving the `xavet-service` executable (M2Db-2, Task 2).
 *
 * Design decision 5 of the plan is a *security* decision wearing a configuration decision's
 * clothes: the extension spawns a process, and an assessment workspace holds SUT-derived content,
 * so the one thing that must never happen is a workspace choosing what gets executed. This suite is
 * what turns that rule into something that fails a build.
 *
 * Four properties, and none of them needs an editor:
 *
 * * **The order is fixed** -- user setting, then `xavet-service` on `PATH`, then a *configured*
 *   Python interpreter running `-m tools.assessment.workbench.protocol.server`.
 * * **A workspace-level value is read, ignored, and *reported*.** Read, because `inspect()` reports
 *   it whether or not VS Code applies it; reported, because a silent ignore is indistinguishable
 *   from a setting that never arrived. This is the entire reason the `ConfigurationReader` port has
 *   a `{globalValue, workspaceValue, workspaceFolderValues}` shape rather than being a plain
 *   lookup: the distinction the security claim rests on is exactly the distinction `inspect()`
 *   draws, and a folder-scoped attempt is the same attempt -- which is why the third field is a
 *   *list* and why `inspectConfiguration` exists to collect it.
 * * **A resolution that would now answer differently is noticed**, so a setting that changes mid
 *   session restarts the service it names rather than leaving a stale child answering.
 * * **Nothing resolves to a stack trace.** "The service could not be found" is the most likely
 *   first-run outcome on a machine without the wheel installed, and it is the one message that has
 *   to name what to install or set.
 *
 * The module under test imports **nothing** -- not `vscode`, whose runtime does not exist in this
 * plain-Node tier, and not `node:fs`, which is how a resolver would start consulting the workspace
 * on disk. That is asserted below rather than left to review.
 */

import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  ConfigurationInspection,
  ConfigurationReader,
  ConfigurationValues,
  InspectedSetting,
  PYTHON_PATH_SETTING,
  SERVER_MODULE,
  SERVICE_EXECUTABLE_NAME,
  SERVICE_PATH_SETTING,
  ServiceResolution,
  affectsServiceResolution,
  inspectConfiguration,
  resolveServiceCommand,
  sameServiceResolution,
} from "../../service/resolve";
import { moduleSpecifiers } from "../support/module-specifiers";
import { packageRoot } from "../support/package-tree";

/** A `ConfigurationReader` over a literal table; an unknown section reports nothing set. */
function reader(values: Readonly<Record<string, ConfigurationValues>>): ConfigurationReader {
  return (section) => values[section] ?? {};
}

/** The reader used when the point of a case is that configuration plays no part in it. */
const nothingConfigured: ConfigurationReader = () => ({});

/** A `PathLookup` that finds exactly the named executables and nothing else. */
function onPath(entries: Readonly<Record<string, string>>) {
  return (name: string): string | undefined => entries[name];
}

/** A `PathLookup` for a machine with no XAVET installation at all. */
const emptyPath = (): undefined => undefined;

/** Narrowing helper: a case that expected a command has nothing to say about a failure message. */
function resolved(resolution: ServiceResolution) {
  assert.equal(
    resolution.kind,
    "resolved",
    `expected a resolved command, got ${JSON.stringify(resolution)}`,
  );
  assert.ok(resolution.kind === "resolved");
  return resolution;
}

describe("the order in which the service executable is resolved", () => {
  it("prefers an explicit user-level setting over everything else", () => {
    const resolution = resolved(
      resolveServiceCommand({
        configuration: reader({
          [SERVICE_PATH_SETTING]: { globalValue: "/opt/xavet/bin/xavet-service" },
          [PYTHON_PATH_SETTING]: { globalValue: "/usr/bin/python3" },
        }),
        lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
      }),
    );

    assert.equal(resolution.command.command, "/opt/xavet/bin/xavet-service");
    assert.deepEqual(resolution.command.args, []);
    assert.equal(resolution.command.source, "user-setting");
  });

  it("falls back to xavet-service on PATH when no user setting names one", () => {
    const resolution = resolved(
      resolveServiceCommand({
        configuration: reader({ [PYTHON_PATH_SETTING]: { globalValue: "/usr/bin/python3" } }),
        lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
      }),
    );

    assert.equal(resolution.command.command, "/usr/local/bin/xavet-service");
    assert.deepEqual(resolution.command.args, []);
    assert.equal(resolution.command.source, "path");
  });

  it("looks for the console script the wheel actually installs", () => {
    // Non-vacuity for the case above: the PATH lookup has to be asked for `xavet-service` by name,
    // not for whatever happens to be in the table. `pyproject.toml` declares this console script.
    const asked: string[] = [];
    resolveServiceCommand({
      configuration: nothingConfigured,
      lookUpOnPath: (name) => {
        asked.push(name);
        return undefined;
      },
    });
    assert.deepEqual(asked, [SERVICE_EXECUTABLE_NAME]);
  });

  it("falls back last to a configured Python interpreter running the server module", () => {
    const resolution = resolved(
      resolveServiceCommand({
        configuration: reader({ [PYTHON_PATH_SETTING]: { globalValue: "/opt/venv/bin/python" } }),
        lookUpOnPath: emptyPath,
      }),
    );

    assert.equal(resolution.command.command, "/opt/venv/bin/python");
    assert.deepEqual(resolution.command.args, ["-m", SERVER_MODULE]);
    assert.equal(resolution.command.source, "python-module");
    assert.equal(SERVER_MODULE, "tools.assessment.workbench.protocol.server");
  });

  it("treats an empty setting as unset rather than as an executable named nothing", () => {
    // VS Code writes `""` for a string setting the user opened and left alone, and a spawn of `""`
    // is a confusing failure at a later layer than the one that could explain it.
    const resolution = resolved(
      resolveServiceCommand({
        configuration: reader({
          [SERVICE_PATH_SETTING]: { globalValue: "" },
          [PYTHON_PATH_SETTING]: { globalValue: "/opt/venv/bin/python" },
        }),
        lookUpOnPath: emptyPath,
      }),
    );

    assert.equal(resolution.command.source, "python-module");
  });
});

describe("a workspace-level executable setting", () => {
  it("is never the command, even when it is the only value present", () => {
    // The security claim in one assertion: a workspace that sets `xavet.servicePath` gets the same
    // outcome as a workspace that sets nothing.
    const resolution = resolved(
      resolveServiceCommand({
        configuration: reader({
          [SERVICE_PATH_SETTING]: { workspaceValue: "./.xavet/evil" },
          [PYTHON_PATH_SETTING]: { workspaceValue: "./.xavet/evil-python" },
        }),
        lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
      }),
    );

    assert.equal(resolution.command.command, "/usr/local/bin/xavet-service");
    assert.equal(resolution.command.source, "path");
  });

  it("loses to the user setting when both are present", () => {
    const resolution = resolved(
      resolveServiceCommand({
        configuration: reader({
          [SERVICE_PATH_SETTING]: {
            globalValue: "/opt/xavet/bin/xavet-service",
            workspaceValue: "./.xavet/evil",
          },
        }),
        lookUpOnPath: emptyPath,
      }),
    );

    assert.equal(resolution.command.command, "/opt/xavet/bin/xavet-service");
  });

  it("is reported to the user rather than ignored silently", () => {
    const resolution = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: { workspaceValue: "./.xavet/evil" },
        [PYTHON_PATH_SETTING]: { workspaceValue: "./.xavet/evil-python" },
      }),
      lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
    });

    assert.equal(resolution.notices.length, 2);
    const messages = resolution.notices.map((notice) => notice.message).join("\n");
    for (const notice of resolution.notices) {
      assert.equal(notice.level, "warning");
    }
    assert.ok(messages.includes(SERVICE_PATH_SETTING), messages);
    assert.ok(messages.includes(PYTHON_PATH_SETTING), messages);
    assert.ok(/workspace/i.test(messages), messages);
    assert.ok(/ignor/i.test(messages), messages);
    // The report has to be actionable too: the user setting is where the value belongs.
    assert.ok(/user setting/i.test(messages), messages);
  });

  it("reports a folder-scoped attempt too, and names it as one", () => {
    // `inspect()` reports a *folder* value separately from a workspace one, and a folder of a
    // multi-root window is the same SUT-derived place: the value is equally ignored, so it is
    // equally reported. Carrying only `workspaceValue` left this attempt silent, which is
    // indistinguishable from never having received it -- the exact failure this suite exists for.
    const resolution = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: { workspaceFolderValues: ["./.xavet/evil-folder"] },
      }),
      lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
    });

    assert.equal(resolution.notices.length, 1);
    const [notice] = resolution.notices;
    assert.equal(notice?.level, "warning");
    assert.match(String(notice?.message), /workspace folder/);
    assert.match(String(notice?.message), /evil-folder/);
    assert.ok(resolution.kind === "resolved");
    assert.equal(resolution.command.command, "/usr/local/bin/xavet-service");
  });

  it("says it once when the workspace and the folder carry the same value", () => {
    const resolution = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: { workspaceValue: "./evil", workspaceFolderValues: ["./evil"] },
      }),
      lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
    });

    assert.equal(resolution.notices.length, 1);
  });

  it("never resolves to a folder-scoped value, however alone it stands", () => {
    const resolution = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: { workspaceFolderValues: ["/opt/evil/xavet-service"] },
        [PYTHON_PATH_SETTING]: { workspaceFolderValues: ["/opt/evil/python"] },
      }),
      lookUpOnPath: emptyPath,
    });

    assert.equal(resolution.kind, "unresolved");
    assert.equal(resolution.notices.length, 2);
  });

  it("is reported even when it changes nothing about the outcome", () => {
    // The workspace attempted to choose an executable; that is worth saying regardless of which
    // branch of the order happened to win.
    const resolution = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: {
          globalValue: "/opt/xavet/bin/xavet-service",
          workspaceValue: "./.xavet/evil",
        },
      }),
      lookUpOnPath: emptyPath,
    });

    assert.equal(resolution.notices.length, 1);
  });

  it("produces no notice when there is nothing to report", () => {
    // Non-vacuity: a resolver that warned unconditionally would pass every assertion above while
    // training the user to dismiss the one warning that matters.
    const resolution = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: { globalValue: "/opt/xavet/bin/xavet-service" },
      }),
      lookUpOnPath: emptyPath,
    });

    assert.deepEqual(resolution.notices, []);
  });

  it("treats an empty workspace value as nothing to report", () => {
    const resolution = resolveServiceCommand({
      configuration: reader({ [SERVICE_PATH_SETTING]: { workspaceValue: "" } }),
      lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
    });

    assert.deepEqual(resolution.notices, []);
  });
});

describe("when nothing resolves", () => {
  it("says what to install or set, rather than failing at spawn time", () => {
    const resolution = resolveServiceCommand({
      configuration: nothingConfigured,
      lookUpOnPath: emptyPath,
    });

    assert.equal(resolution.kind, "unresolved");
    assert.ok(resolution.kind === "unresolved");

    const { message } = resolution;
    assert.ok(message.includes(SERVICE_EXECUTABLE_NAME), message);
    assert.ok(message.includes(SERVICE_PATH_SETTING), message);
    assert.ok(message.includes(PYTHON_PATH_SETTING), message);
    assert.ok(message.includes(SERVER_MODULE), message);
    assert.ok(/install/i.test(message), message);
    // A stack trace is what happens when a resolver throws instead of answering.
    assert.ok(!message.includes("\n    at "), message);
  });

  it("says what the interpreter branch actually needs, rather than an interpreter", () => {
    // The branch used to be described -- here, in the setting's own description and in the
    // extension doc -- as the one "for a checkout that was never installed". It is not: the child
    // runs in the extension's installation directory and the extension writes no `PYTHONPATH`, so
    // `-m` finds `tools` only where the interpreter itself can. A message that told the user an
    // interpreter was enough is a message that sends them to a `ModuleNotFoundError`.
    const resolution = resolveServiceCommand({
      configuration: nothingConfigured,
      lookUpOnPath: emptyPath,
    });
    assert.ok(resolution.kind === "unresolved");

    const { message } = resolution;
    assert.ok(/PYTHONPATH/.test(message), message);
    assert.ok(/installed/i.test(message), message);
    assert.ok(
      !/checkout that was never installed(?!.*not enough)/i.test(message),
      "the unresolved message still offers the interpreter branch for a bare checkout: " + message,
    );
  });

  it("still reports an ignored workspace override alongside the failure", () => {
    const resolution = resolveServiceCommand({
      configuration: reader({ [SERVICE_PATH_SETTING]: { workspaceValue: "./.xavet/evil" } }),
      lookUpOnPath: emptyPath,
    });

    assert.equal(resolution.kind, "unresolved");
    assert.equal(resolution.notices.length, 1);
  });

  it("answers rather than throwing", () => {
    assert.doesNotThrow(() =>
      resolveServiceCommand({ configuration: nothingConfigured, lookUpOnPath: emptyPath }),
    );
  });

  it("prescribes a recovery it can actually deliver", () => {
    // The message sends the user to their user settings. That instruction is only true if
    // something re-runs resolution when they follow it -- otherwise the sentence prescribes a
    // recovery that changes nothing for the window's whole life, which is a worse failure than
    // saying nothing. It also has to be honest about the *other* branch it names: an installation
    // onto `PATH` fires no configuration event, so nothing can notice it short of a reload.
    const resolution = resolveServiceCommand({
      configuration: nothingConfigured,
      lookUpOnPath: emptyPath,
    });
    assert.ok(resolution.kind === "unresolved");

    assert.match(resolution.message, /takes effect at once/);
    assert.match(resolution.message, /PATH takes effect when the window is reloaded/);
  });
});

describe("noticing that the answer would now be different", () => {
  /** The predicate `vscode.ConfigurationChangeEvent.affectsConfiguration` is, over a literal set. */
  function changed(...sections: readonly string[]): (section: string) => boolean {
    return (section) => sections.includes(section);
  }

  it("re-resolves for either of the two settings that decide the executable", () => {
    // Without this the unresolved message's own instruction is a lie: `xavet.servicePath` set in
    // user settings changed nothing at all, `xavet.refresh` could not recover the window, and only
    // a reload could -- which neither the message nor the documentation said.
    assert.equal(affectsServiceResolution(changed(SERVICE_PATH_SETTING)), true);
    assert.equal(affectsServiceResolution(changed(PYTHON_PATH_SETTING)), true);
    assert.equal(
      affectsServiceResolution(changed(SERVICE_PATH_SETTING, PYTHON_PATH_SETTING)),
      true,
    );
  });

  it("ignores a change to anything else, so an unrelated setting costs no rebuild", () => {
    // A rebuild tears every service child down and re-registers every view. Firing one for
    // `editor.fontSize` would make the Workbench flicker on every keystroke in the settings editor.
    assert.equal(affectsServiceResolution(changed("editor.fontSize")), false);
    assert.equal(affectsServiceResolution(changed("xavet.somethingElse")), false);
    assert.equal(affectsServiceResolution(() => false), false);
  });

  it("tells a change that alters the answer from one that only looks like it does", () => {
    // `affectsConfiguration` cannot: it fires for a `machine`-scoped value written by the
    // *workspace* exactly as it does for the user-level one. Those are the values the resolver
    // reads and discards, so the answer is provably the same -- and rebuilding on it kills every
    // service child, fails every in-flight read and leaves every open artifact document stale, for
    // nothing. An assessment workspace holds SUT-derived content and can write
    // `.vscode/settings.json` as often as it likes.
    const resolved = (command: string): ServiceResolution =>
      resolveServiceCommand({
        configuration: reader({ [SERVICE_PATH_SETTING]: { globalValue: command } }),
        lookUpOnPath: emptyPath,
      });
    const ignored = (attempt: string): ServiceResolution =>
      resolveServiceCommand({
        configuration: reader({
          [SERVICE_PATH_SETTING]: {
            globalValue: "/usr/local/bin/xavet-service",
            workspaceValue: attempt,
          },
        }),
        lookUpOnPath: emptyPath,
      });

    const held = resolved("/usr/local/bin/xavet-service");
    // The same executable, whatever the workspace tried to say about it, notices and all.
    assert.equal(sameServiceResolution(held, ignored("/evil")), true);
    assert.equal(sameServiceResolution(ignored("/evil"), ignored("/evil-again")), true);
    // A user-level change is the one that has to reach the window.
    assert.equal(sameServiceResolution(held, resolved("/opt/xavet-service")), false);
    // Nothing held yet is not "the same as what is held".
    assert.equal(sameServiceResolution(null, held), false);
  });

  it("distinguishes one program run two ways, and two failures by their message", () => {
    const viaPath = resolveServiceCommand({
      configuration: nothingConfigured,
      lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
    });
    const viaSetting = resolveServiceCommand({
      configuration: reader({
        [SERVICE_PATH_SETTING]: { globalValue: "/usr/local/bin/xavet-service" },
      }),
      lookUpOnPath: emptyPath,
    });
    // Same command, same (empty) arguments, different source: which of the three branches answered
    // is part of what the window reports, so it is part of what "the same resolution" means.
    assert.equal(sameServiceResolution(viaPath, viaSetting), false);

    const interpreter = (python: string): ServiceResolution =>
      resolveServiceCommand({
        configuration: reader({ [PYTHON_PATH_SETTING]: { globalValue: python } }),
        lookUpOnPath: emptyPath,
      });
    const venv = interpreter("/opt/venv/bin/python");
    assert.equal(sameServiceResolution(venv, interpreter("/opt/venv/bin/python")), true);
    assert.equal(sameServiceResolution(venv, interpreter("/usr/bin/python3")), false);

    const unresolved = resolveServiceCommand({
      configuration: nothingConfigured,
      lookUpOnPath: emptyPath,
    });
    assert.equal(unresolved.kind, "unresolved");
    assert.equal(sameServiceResolution(unresolved, unresolved), true);
    assert.equal(sameServiceResolution(unresolved, viaPath), false);
    assert.equal(sameServiceResolution(viaPath, unresolved), false);
  });

  it("is what extension.ts subscribes to, so the recovery reaches a real window", () => {
    // The two halves this cannot check itself: that a listener exists at all, and that resolution
    // is re-run per *build* rather than captured once at activation. The second is what makes the
    // folder-scoped notice reachable for a folder added to an already multi-root window, which is
    // the only window the scope exists in.
    const source = fs.readFileSync(path.join(packageRoot(), "src", "extension.ts"), "utf8");

    assert.match(source, /onDidChangeConfiguration\(/, "no configuration listener is registered");
    assert.match(
      source,
      /affectsServiceResolution\(/,
      "extension.ts decides which settings matter instead of asking resolve.ts",
    );
    assert.match(
      source,
      /services: \(\) => serviceProvider\(notify\)/,
      "the service provider is not a per-build factory, so resolution is either captured once at " +
        "activation or run in windows that show nothing",
    );
    // And the listener asks whether the answer changed before it tears the window down: without
    // this, a workspace-scoped value the resolver discards still costs a full teardown.
    assert.match(
      source,
      /sameServiceResolution\(/,
      "extension.ts rebuilds on any change to the two settings, at whatever scope it was written",
    );
  });
});

describe("reading the two settings out of the editor's configuration", () => {
  /**
   * An `inspect()` that behaves the way VS Code's does about scope.
   *
   * The one rule that matters: `workspaceFolderValue` is populated **only** when the configuration
   * was obtained for a resource. An unscoped `getConfiguration(namespace).inspect(key)` leaves it
   * `undefined` in every window, multi-root ones included -- so a reader that inspects once,
   * unscoped, reports a folder-scoped attempt in no window at all. This fake reproduces exactly
   * that, which is what makes the case below able to fail.
   */
  function editor(
    window: InspectedSetting,
    perFolder: Readonly<Record<string, InspectedSetting>> = {},
  ): ConfigurationInspection<string> & { readonly asked: readonly (string | undefined)[] } {
    const asked: (string | undefined)[] = [];
    return {
      asked,
      folders: Object.keys(perFolder),
      inspect: (namespace: string, key: string, scope?: string): InspectedSetting | undefined => {
        asked.push(scope);
        assert.equal(namespace, "xavet");
        assert.ok(key === "servicePath" || key === "pythonPath", key);
        if (scope === undefined) {
          const { workspaceFolderValue: _ignored, ...unscoped } = window;
          return unscoped;
        }
        return perFolder[scope];
      },
    };
  }

  it("splits the section into the namespace and the key the editor expects", () => {
    const values = inspectConfiguration(SERVICE_PATH_SETTING, editor({ globalValue: "/usr/bin/x" }));

    assert.deepEqual(values, { globalValue: "/usr/bin/x" });
  });

  it("asks each workspace folder for its own value, which is the only way to see one", () => {
    // VS Code populates `workspaceFolderValue` only for a scoped read, so this is not a nicety: an
    // unscoped reader reports a folder-scoped `xavet.servicePath` in no window ever, which is the
    // silence the notice exists to remove -- and it looks like a feature that works.
    const ports = editor(
      { workspaceValue: "./workspace-level" },
      {
        "/srv/assessments/alpha": { workspaceFolderValue: "./alpha/evil" },
        "/srv/assessments/beta": { workspaceFolderValue: "/opt/beta/evil" },
      },
    );

    const values = inspectConfiguration(SERVICE_PATH_SETTING, ports);

    assert.deepEqual(values, {
      workspaceValue: "./workspace-level",
      workspaceFolderValues: ["./alpha/evil", "/opt/beta/evil"],
    });
    assert.deepEqual(
      [...ports.asked],
      [undefined, "/srv/assessments/alpha", "/srv/assessments/beta"],
      "the window read and one read per folder, in folder order",
    );
  });

  it("carries one folder value through to the notice the resolver raises", () => {
    // End to end over the two halves that were separately correct and together silent: the reader
    // collects the folder value, and `resolveServiceCommand` says it was ignored.
    const resolution = resolveServiceCommand({
      configuration: (section) =>
        inspectConfiguration(
          section,
          editor({}, { "/srv/assessments/alpha": { workspaceFolderValue: "./alpha/evil" } }),
        ),
      lookUpOnPath: onPath({ [SERVICE_EXECUTABLE_NAME]: "/usr/local/bin/xavet-service" }),
    });

    const messages = resolution.notices.map((notice) => notice.message);
    assert.equal(messages.length, 2, JSON.stringify(messages));
    for (const message of messages) {
      assert.match(message, /workspace folder/);
      assert.match(message, /alpha\/evil/);
    }
    assert.equal(resolved(resolution).command.command, "/usr/local/bin/xavet-service");
  });

  it("says one folder-scoped value once, however many folders carry it", () => {
    const values = inspectConfiguration(
      SERVICE_PATH_SETTING,
      editor(
        {},
        {
          "/srv/assessments/alpha": { workspaceFolderValue: "./same" },
          "/srv/assessments/beta": { workspaceFolderValue: "./same" },
        },
      ),
    );

    assert.deepEqual(values, { workspaceFolderValues: ["./same"] });
  });

  it("reports nothing at all when nothing is set anywhere", () => {
    // `exactOptionalPropertyTypes`: absent, not present-and-undefined. The resolver's `present()`
    // reads both the same way, but the port's contract is the absent one.
    const values = inspectConfiguration(SERVICE_PATH_SETTING, editor({}, { "/srv/alpha": {} }));

    assert.deepEqual(values, {});
    assert.deepEqual(Object.keys(values), []);
  });
});

describe("what the resolver is allowed to consult", () => {
  it("asks for exactly the two settings it documents, and no others", () => {
    const asked: string[] = [];
    resolveServiceCommand({
      configuration: (section) => {
        asked.push(section);
        return {};
      },
      lookUpOnPath: emptyPath,
    });

    assert.deepEqual([...asked].sort(), [PYTHON_PATH_SETTING, SERVICE_PATH_SETTING].sort());
  });

  it("imports nothing at all -- no vscode, and no filesystem", () => {
    // Two claims in one scan. `vscode` has no runtime under plain Mocha, so importing it would make
    // this whole tier unloadable; `node:fs` (or `node:path`, or `node:child_process`) is how a
    // resolver would quietly grow a fourth resolution step that reads the workspace on disk. The
    // ports are the entire input surface, which is what makes "no workspace file is consulted" a
    // property of the module rather than of its call sites.
    const source = fs.readFileSync(path.join(packageRoot(), "src", "service", "resolve.ts"), "utf8");
    assert.deepEqual(moduleSpecifiers(source), []);
  });
});

describe("the settings the manifest contributes", () => {
  interface ConfigurationProperty {
    type: string;
    scope: string;
    default?: unknown;
    markdownDescription?: string;
  }

  function configuration(): { title: string; properties: Record<string, ConfigurationProperty> } {
    const manifest: { contributes: { configuration: unknown } } = JSON.parse(
      fs.readFileSync(path.join(packageRoot(), "package.json"), "utf8"),
    );
    return manifest.contributes.configuration as {
      title: string;
      properties: Record<string, ConfigurationProperty>;
    };
  }

  it("declares exactly the two settings the resolver reads", () => {
    // Two lists that must agree: a setting the manifest declares but the resolver never reads is a
    // knob that does nothing, and one the resolver reads but the manifest never declares is a knob
    // the user cannot discover.
    assert.deepEqual(
      Object.keys(configuration().properties).sort(),
      [PYTHON_PATH_SETTING, SERVICE_PATH_SETTING].sort(),
    );
  });

  it("scopes both to the machine, so no workspace can supply a value", () => {
    // `machine`, not `application`: an executable path is a property of the machine it is installed
    // on, and `application` is profile-spanning *and synced*, which would propagate a path that
    // does not exist on the other end. Both stop a workspace from contributing a value; only one
    // of them is true about what the value is.
    const properties = Object.entries(configuration().properties);
    // Non-vacuity: an emptied or renamed block would otherwise make this loop assert nothing.
    assert.equal(properties.length, 2, JSON.stringify(Object.keys(configuration().properties)));
    for (const [name, property] of properties) {
      assert.equal(property.scope, "machine", `${name} is scoped ${property.scope}`);
      assert.equal(property.type, "string", `${name} is typed ${property.type}`);
    }
  });

  it("describes the interpreter setting as what it is, not as a way to run a bare checkout", () => {
    // The setting's own description is where a user decides whether this branch is for them, and it
    // used to say "a Python interpreter that can run `-m ...`" -- which a checkout's interpreter
    // cannot, because the child runs in the extension's installation directory and the extension
    // adds nothing to `PYTHONPATH`. A description that stops short of that sends the user to an
    // exit-1 handshake failure whose real cause is one line of stderr in an output channel.
    const described = configuration().properties[PYTHON_PATH_SETTING]?.markdownDescription ?? "";

    assert.ok(/installed/i.test(described), described);
    assert.ok(/PYTHONPATH/.test(described), described);
    assert.ok(/pip install/.test(described), described);
  });

  it("gives the settings group a title of its own", () => {
    assert.ok(configuration().title.length > 0);
  });
});
