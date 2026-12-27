# The VS Code extension

The extension **XAVET Assessor Workbench** shows an assessment workspace in VS Code Desktop: its status, the imported
SUT profile, the scope and the plan. **It only reads.** Every step that changes something is a command of `xavet`.

How to prepare a workspace is in the [user guide](user-guide.md), which also explains the terms. The commands are in
the [CLI reference](assessor-workbench-cli.md). The extension gets its data from the program `xavet-service` over the
[`xavet/1` protocol](assessor-workbench-protocol.md). The code is in `clients/vscode/`; its
[README](../clients/vscode/README.md) is for developers.

## 1. Installation from source

There is no package to install into VS Code yet. You build the extension and start VS Code with it. You need:

- Python 3.11 or newer, for `xavet-service`;
- Node 24 or newer, to build the extension;
- VS Code Desktop 1.134 or newer. The tests run on 1.134.0 only.

Run this in the root directory of the repository:

```sh
python -m pip install .
npm --prefix clients/vscode ci
npm --prefix clients/vscode run compile
```

The first command puts `xavet` and `xavet-service` into your Python environment. If you followed the user guide, they
are there already.

Then open a workspace. Its directory must be the folder that you open, not a folder above it:

```sh
code --extensionDevelopmentPath="$PWD/clients/vscode" /path/to/assessment-workspace
```

VS Code asks whether you trust the folder. The extension shows nothing until you do (section 5).

## 2. What it shows

The views are in the **XAVET** container of the Activity Bar:

| View | Id | Content | The same data in the CLI |
| --- | --- | --- | --- |
| Workspace | `xavet.workspace` | status, tracked objects, last operation, the result of the validation, possible repairs, the holder of the lock | `xavet workspace show`, `xavet workspace validate` |
| Intake | `xavet.intake` | the imported SUT profile | `xavet intake show` |
| Scope | `xavet.scope` | the layers, operations, criteria and gates that apply | `xavet scope show` |
| Plan | `xavet.plan` | the documents of the plan | `xavet plan review` without `--confirm` |

- A view shows everything that the service sent, with the names of the JSON output of `xavet`.
- Issues stand beside the data and do not replace it. Their codes are in section 5.3 of the CLI reference.
- A step that was not done yet is a state, not an error: a new workspace has no profile and no plan.
- If a lock is held, the Workspace view says so first. Another command is working there, and the rest can be out of
  date.
- If the window has several folders, each one is a workspace of its own. A folder that is not a workspace does not
  disturb the others.

**The documents of the plan** open as read-only JSON files when you select them in the Plan view. You can search and
compare them like any file. The text is laid out like the JSON output of `xavet`: indented by two spaces, with sorted
keys. One thing can differ: a number such as `1.0` is shown as `1`.

**The views do not follow changes by themselves.** After you ran a command of `xavet`, run `XAVET: Refresh`. Open
documents are refreshed with the views.

## 3. Commands

They are in the Command Palette when at least one folder is open in a trusted window. They cover all open workspaces.

| Command | Id | What it does |
| --- | --- | --- |
| `XAVET: Show Workspace` | `xavet.showWorkspace` | Reads the workspace and writes the answer to the output channel: success or failure, with the issue codes. |
| `XAVET: Validate Workspace` | `xavet.validateWorkspace` | Does the same with the validation of the workspace. |
| `XAVET: Refresh` | `xavet.refresh` | Reads the content of all views again. |

**Messages** go to the output channel **XAVET Assessor Workbench** (View > Output), and so does everything that the
service writes to its error output. A warning or an error also appears once as a notification. After five notifications
a window shows no more of them, and the channel still gets everything.

## 4. How it finds the service

The extension starts one `xavet-service` process for each workspace, when a view or a command first needs it. It takes
the first of these that is there:

1. the setting `xavet.servicePath`: the absolute path of the `xavet-service` program;
2. `xavet-service` on the `PATH` of VS Code. Relative entries of `PATH` are skipped;
3. the setting `xavet.pythonPath`: the absolute path of a Python interpreter. The extension runs
   `-m tools.assessment.workbench.protocol.server` with it. XAVET must be installed for this interpreter; a copy of
   the repository alone is not enough.

If you start VS Code from the desktop, its `PATH` usually does not contain your virtual environment. Then set
`xavet.servicePath` in your user settings, for example to `.venv/bin/xavet-service` with the full path before it.

A changed setting works at once. After an installation into a directory of `PATH`, reload the window.

**A workspace cannot choose the program.** It holds content that comes from the assessed toolchain, and such content
must not decide what runs on your computer:

- Both settings are valid in your user settings only. A value in the settings of a workspace or a folder is never
  used. VS Code 1.134.0 does not even pass it to the extension; if another version does, the extension warns you.
- The service runs in the directory of the extension, not in the workspace. So it cannot load Python code from there.

| Problem | What to do |
| --- | --- |
| "No XAVET service executable could be found" | Install XAVET, or set one of the two settings. |
| The service stops with exit code 1 after `xavet.pythonPath` was set | XAVET is not installed for that interpreter. Install it there, or set `xavet.servicePath`. |
| The service does not answer within 30 seconds | The request fails. The next refresh starts a new process. |
| A view stays empty | Read the output channel. |

When the window closes, the extension ends its processes. It first closes their input, and sends a signal only to one
that does not end by itself.

## 5. Workspace Trust

In a folder that you do not trust, the extension registers no view, opens no document and starts no process. It says
so in a notification and in the empty views. When you trust the folder, the views appear without a reload.

The context key `xavet.state` holds the state of the window:

| Value | Meaning |
| --- | --- |
| `inactive` | The extension has not started, or has ended. |
| `trust-required` | The folder is not trusted. |
| `no-workspace` | No folder is open. |
| `ready` | At least one folder is open in a trusted window. It need not be a workspace. |

## 6. Limits

- **It changes nothing.** Import, review, freeze and repair are commands of `xavet`.
- **It does not show sessions.** Trials, evidence, checkpoints, gates, verdicts and reports are in the CLI only.
- **It does not show ARXML results.** The same holds for schema checks, the content of an ARXML file and comparisons.
- **It decides nothing.** All data comes from the service. The extension does not check a digest or a verdict itself.
- **There is no installable package**, and no statement about which versions of VS Code are supported. The version in
  section 1 is the oldest one that has the needed interfaces.
- **Remote SSH is not supported.** Nobody has defined where the service is looked for there.
- **Symbolic links are resolved.** The extension uses the real path of a folder, so the path in a view can differ from
  the one that you opened.
