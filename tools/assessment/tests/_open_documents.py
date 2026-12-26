"""The Markdown documents of the public copy.

The list that the public copy is made from is closed, so the open tests have this one. A test beside the
closed list holds the two equal.
"""

from __future__ import annotations

OPEN_DOCUMENTS = (
    "CONTRIBUTING.md",
    "README.md",
    "SECURITY.md",
    "clients/vscode/README.md",
    "clients/vscode/src/protocol/README.md",
    "docs/assessment-applicability-matrix.md",
    "docs/assessment-criteria-catalog.md",
    "docs/assessment-criteria-index.md",
    "docs/assessment-finding-mapping.md",
    "docs/assessment-gates-v0.1.md",
    "docs/assessment-methodology.md",
    "docs/assessment-report-template.md",
    "docs/assessment-vocabulary.md",
    "docs/assessor-workbench-cli.md",
    "docs/assessor-workbench-extension.md",
    "docs/assessor-workbench-protocol.md",
    "docs/reference-epb-interfaces.md",
    "docs/sut-developer-information-request.md",
    "docs/user-guide.md",
    "tools/assessment/workbench/protocol/README.md",
)

#: The trusted reference is not edited, and these documents name files that the public copy does not
#: hold. Only their links are checked.
REFERENCE_DOCUMENTS = (
    "reference/epb/PROVENANCE.md",
    "reference/epb/README.md",
    "reference/epb/arch/COVERAGE.md",
    "reference/epb/suite/README.md",
)
