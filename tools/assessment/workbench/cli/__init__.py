"""The `xavet` command-line interface over the workbench application services.

This package is a **thin, faithful wrapper**. It parses arguments, calls exactly one public
application-service function per invocation, renders the :class:`~tools.assessment.workbench.errors.
Result` that function returned, and turns it into a process exit code. It contains **no assessment
logic and no workspace logic of its own** -- no validation, no state machine, no derived field, not
even a convenience default that the service layer does not already have.

That is a deliberate, load-bearing constraint rather than a stylistic preference. M2Db's VS Code
extension will call the *same* service functions directly, across a stdio protocol, and M2Dc's
parity tests will assert that the two front ends produce byte-identical output. Any behaviour this
package added on its own would exist on one side of that comparison only, so `--format json` emits
exactly `Result.to_json()` and nothing else: the service functions' results *are* the parity
contract, and this CLI's job is to prove they already are.
"""
