/**
 * The editor-side wiring of `service/resolve.ts`'s `ConfigurationReader` port, for the host tier.
 *
 * The *rule* is `inspectConfiguration`'s and is imported, never re-implemented: what a host suite
 * needs is only the three lines that hand it VS Code's own `workspaceFolders` and `inspect`.
 *
 * The naive alternative is one unscoped `getConfiguration(section).inspect(key)` with no folder
 * loop, which is exactly the shape a review round had to fix: VS Code populates
 * `workspaceFolderValue` only for a *resource-scoped* read, so an unscoped reader reports no
 * folder-scoped attempt in any window. A host tier exercising a copy of that defect is precisely
 * the tier that cannot see the fix, which is why the reader here is the one that ships.
 *
 * The only module under `src/test/support/` that imports `vscode`: it is meaningless outside a
 * running Extension Host, and the plain-Node unit tier neither needs nor may load it.
 */

import * as vscode from "vscode";

import { ConfigurationValues, inspectConfiguration } from "../../service/resolve";

/** One setting, read exactly as the extension reads it: scoped per folder, then unscoped. */
export function inspectSetting(section: string): ConfigurationValues {
  return inspectConfiguration<vscode.Uri>(section, {
    folders: (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri),
    inspect: (namespace: string, key: string, scope?: vscode.Uri) =>
      vscode.workspace.getConfiguration(namespace, scope).inspect<string>(key),
  });
}
