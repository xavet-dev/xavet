# `clients/vscode/src/protocol/`

The headless half of the `xavet/1` client. **Nothing here may import `vscode`**; the
extension layer is beside it. The rule is enforced by
`src/test/unit/headless.test.ts`, which scans every `.ts` file under this directory for an import of
the VS Code API in any of its spellings.

| File | Holds |
| --- | --- |
| `framing.ts` | the NDJSON codec — the same byte contract as `tools/assessment/workbench/protocol/framing.py`, exercised against the *same* committed fixtures |
| `client.ts` | request/response correlation by `id`, the handshake, the protocol-version check and the capability check |

`framing.ts` deliberately reads the fixture corpus out of the server's own package rather than from a
copy: two copies would be two contracts that merely started out equal. The paths are resolved by
`src/test/support/package-tree.ts`, which throws rather than returning a fallback, so a moved corpus
fails loudly instead of turning every conformance case into a silent pass.

This directory was created ahead of its contents so the guard had a scan root from the moment the
package did: a guard that treats "the directory is missing" as "the directory is clean" is a guard
that stops guarding the first time someone moves it. `headless.test.ts` therefore also asserts that
the scan root resolves and that the walker returns files when pointed at a populated tree.

The normative contract is `docs/assessor-workbench-protocol.md`; the server side of it lives in
`tools/assessment/workbench/protocol/`.
