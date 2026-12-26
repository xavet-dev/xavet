"""M2Db-1 acceptance suite -- the Python half.

This module restates M2Db-1's own deliverables as executable assertions, in the same shape as
`test_m2da_acceptance.py` and `test_m2c2_acceptance.py` before it: what the milestone shipped, what
it deliberately did **not** ship, and the properties the freeze depends on.

**Acceptance responsibilities are split by language, never faked across the boundary.** Extensibility
rules 1, 2, 3 and 6 are properties of the *schemas and the registry*, so they are checked here. Rules
4 and 5 are properties of the *client* -- "an old client ignores unknown capabilities" and "a new
client checks a capability before calling it" -- and a Python test cannot prove either without
running Node. They live in `clients/vscode/src/test/unit/acceptance.test.ts` and nowhere else; the
only thing this module says about them is that the module asserting them exists, which is a claim
about the repository rather than about TypeScript behaviour.

**What is new here rather than restated.** `test_protocol_contract.py` already validates the schemas
and their fixtures; `test_protocol_{framing,session,dispatch,server}.py` already drive the server.
This suite adds the four things only a freeze needs:

1. **Byte stability.** Every file under `schemas/` and `fixtures/` is pinned by SHA-256. After the
   freeze an edit to a frozen artifact must fail a test rather than ship quietly -- and the pins are
   deliberately over the *bytes*, not over the parsed documents, because a reformatting that changes
   no meaning still changes the corpus both languages compare byte for byte.
2. **Fixture-category completeness.** All five committed categories must be populated, so v1 cannot
   be frozen with a declared part of the contract missing.
3. **The document and the code agree.** The method surface table in
   `docs/assessor-workbench-protocol.md` section 3 is parsed and compared against
   `dispatch.REGISTRY`. The normative document is the contract; a table that drifted from the
   registry would make the contract wrong in the one place a reader is most likely to trust it.
4. **The boundaries M2Db-1 promised not to cross.** No new runtime dependency, nothing imported
   outside `tools`/stdlib/`jsonschema`, no assessment logic in the protocol package, and no M2Db-2 or
   M2Dc concept anywhere in it.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Iterable

import pytest

from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._arxml_doubles import identifiers as _identifiers
from tools.assessment.tests._protocol_fixtures import (
    CONTRACT_DOC,
    FIXTURES_DIR,
    PROTOCOL_DIR,
    REPO_ROOT,
    SCHEMAS_DIR,
    binding_of,
    digest_of,
    frozen_files,
)
from tools.assessment.workbench import intake_service, plan_service, scope_service, workspace
from tools.assessment.workbench.errors import Issue, Result
from tools.assessment.workbench.protocol import dispatch, framing, server, session

#: Where the *other* half of this milestone's acceptance evidence lives. Only the paths are shared
#: with `_protocol_fixtures.py`; every claim below is restated in this module on purpose, because an
#: acceptance suite that imported its expectations would be evidence of nothing.
CLIENT_ACCEPTANCE_SUITE = (
    REPO_ROOT / "clients" / "vscode" / "src" / "test" / "unit" / "acceptance.test.ts"
)

#: The five read-only methods of v1.0. `session.initialize` is deliberately not among them: it
#: dispatches onto no application service, `session.py` answers it, and it is therefore neither a
#: registry row nor an advertised capability -- a client cannot discover the method it must already
#: have called in order to discover anything.
V1_READ_ONLY_METHODS = (
    "workspace.show",
    "workspace.validate",
    "intake.show",
    "scope.show",
    "plan.show",
)

#: The seven mutating methods. All M2Dc, all additive under `xavet/1`, none reachable in v1.0.
M2DC_MUTATING_METHODS = (
    "workspace.init",
    "workspace.repair",
    "intake.import-profile",
    "intake.import-reference",
    "plan.build",
    "plan.review.confirm",
    "plan.freeze",
)

#: The CLI's overloaded name, deliberately not carried over: `plan.review` would collide with the
#: future `plan.review.confirm`, so the read-only view is `plan.show`. Named here so the rename
#: cannot silently half-land.
RENAMED_AWAY_METHOD = "plan.review"

#: Every method -> M2Da service binding, as `<module>.<function>`, exactly as the normative
#: document's section 3 table spells it. The protocol adds no assessment logic and no new application
#: service: every row is a function that already shipped in M2Da.
EXPECTED_SERVICE_BINDINGS = {
    "workspace.show": "workspace.open_workspace",
    "workspace.validate": "workspace.validate_workspace",
    "intake.show": "intake_service.get_profile_view",
    "scope.show": "scope_service.get_scope_view",
    "plan.show": "plan_service.get_plan_review_view",
}

#: The M2Da service modules a protocol method is allowed to reach. Anything else under
#: `tools.assessment` is either the frozen deterministic core or another milestone's surface.
SERVICE_MODULES = {
    "workspace": workspace,
    "intake_service": intake_service,
    "scope_service": scope_service,
    "plan_service": plan_service,
}

#: The four modules of the protocol package, package marker excluded.
PROTOCOL_MODULES = (framing, session, dispatch, server)

#: The ten transport error codes of section 4.1, as the closed set the contract declares. Produced by
#: exactly three modules: framing (2), session (6), dispatch (3, one of which -- `params-invalid` --
#: is session's constant reused rather than a second spelling), and by `server.py` none at all.
V1_ERROR_CODES = frozenset(
    {
        "frame-invalid",
        "frame-too-large",
        "request-invalid",
        "protocol-version-unsupported",
        "handshake-required",
        "handshake-duplicate",
        "id-duplicate",
        "method-unknown",
        "params-invalid",
        "internal-error",
    }
)

#: Import roots the protocol package is allowed. Everything here is standard library except `tools`
#: (this repository) and `jsonschema` (declared before M2Da, and the thing that makes the *committed*
#: schemas do the validating rather than a hand-written second opinion of them).
ALLOWED_PROTOCOL_IMPORT_ROOTS = frozenset(
    {
        "__future__",
        "contextlib",
        "dataclasses",
        "importlib",
        "json",
        "jsonschema",
        # `server._neutralize_stream` points descriptors 1 and 2 at the null device when the peer has
        # closed the pipes, so interpreter shutdown cannot rewrite the exit code section 6.2 promises.
        "os",
        "signal",
        "sys",
        "tools",
        "traceback",
        "types",
        "typing",
    }
)

#: The only non-standard-library roots among them.
ALLOWED_NON_STDLIB_ROOTS = frozenset({"tools", "jsonschema"})

#: The `tools.*` modules the protocol package may import. The protocol is a transport: it may reach
#: the M2Da application services and the shared DTOs they are typed in terms of, and nothing else.
#: Reaching `tools.assessment.resolver`, `.schema`, `.applicability`, `.assessment_planner` and the
#: rest of the deterministic core would be assessment logic arriving inside a wire contract.
ALLOWED_TOOLS_IMPORTS = frozenset(
    {
        "tools.assessment.workbench",
        "tools.assessment.workbench.errors",
        "tools.assessment.workbench.protocol",
    }
)

#: Concepts belonging to later milestones, matched case-insensitively against executable string
#: literals and defined/used identifiers across the protocol package. `vscode`/`vsix` are M2Db-2's
#: extension shell and M2Dc's packaging; trust/restricted/remote-ssh are M2Dc; `llm`/`anthropic`/
#: `openai` are M2E. `stdio` is absent from this list and only from this list: banning it inside the
#: stdio implementation would be banning the milestone.
OUT_OF_SCOPE_TOKENS = (
    "vscode",
    "vsix",
    "workspace_trust",
    "restricted_mode",
    "remote_ssh",
    "anthropic",
    "openai",
    "llm",
    "treeview",
    "tree_view",
    "virtual_document",
    "extension_host",
)

#: The five committed fixture categories, each of which must be populated for v1 to be frozen. The
#: oversized-frame case is deliberately absent: a >16 MiB file would be paid for by every clone
#: forever to test a length comparison, so both languages generate it in the test instead.
FIXTURE_CATEGORIES = (
    "schema/valid",
    "schema/invalid",
    "framing/accept",
    "framing/reject",
    "framing/eof-tail",
)

#: **The freeze, as bytes.** SHA-256 of every committed schema and conformance fixture, keyed by its
#: path relative to the protocol package.
#:
#: Pinned over the raw bytes rather than over the parsed documents on purpose. Both language
#: implementations decode the *same* framing fixtures and compare their own encoder's output against
#: them byte for byte, so a reformatting that changes no JSON meaning still changes the contract
#: those comparisons are made against. A digest is also the only form of this guard that cannot be
#: satisfied by editing the guard's own idea of what the file says.
#:
#: Changing an entry here is changing the frozen contract, and is reviewed as such -- see the freeze
#: rule at the top of `docs/assessor-workbench-protocol.md`. Adding one is ordinary: a new method
#: brings new schema and fixture files (extensibility rule 6), and they are declared here in the same
#: commit, exactly as the delta sets in `_wheel_inventory.py` work.
FROZEN_DIGESTS: dict[str, str] = {
    "fixtures/framing/accept/error-response-uncorrelated.bin": "ea67d1c020048feef7d1b6bfc6dd941959e72b3ac8477a1918bdc3d27d413677",
    "fixtures/framing/accept/error-response.bin": "1399d3c2fb6cddaaa698a2bf06b57fe56b8a996488ef8613903a7b4d9c2492fe",
    "fixtures/framing/accept/escaped-control-characters.bin": "7881cb3c88fb31666a561bbdf4bb2b73b2b224d2cbdb31e1896c11fe4f252297",
    "fixtures/framing/accept/handshake-request.bin": "00f69637eea35b6cc3d577700217b99527d6faa1d7742b8da81edcc72bcf99c8",
    "fixtures/framing/accept/handshake-response.bin": "89e6b0435f2eaa0b7df3048f67b6abfead8fef17cc3d8cf17fb59ec9d356a77f",
    "fixtures/framing/accept/non-ascii-strings.bin": "cb38ccc4032288bbfb5a88ed53fcdd85d5aaaa436cd94ecbc96275cbdef05cbe",
    "fixtures/framing/accept/service-request.bin": "77ff729a39a4a651a4e692886c22860fcb28694e1e16913d8fb648f1dadc22b7",
    "fixtures/framing/accept/service-response-failed-result.bin": "5a762c1b5032da09a7f822139b98d5ae3c6f05e32eda5a6b8aa40964f74efe3c",
    "fixtures/framing/accept/service-response-ok.bin": "38ee94a082d0353701e9deb0daacb5208b8ed770615c73849068c88fc9386b02",
    "fixtures/framing/accept/several-frames-in-one-read.bin": "14e58e6d939fa03a681e0031053355ec3e5afb85af72007f7bee5dc71403466e",
    "fixtures/framing/eof-tail/complete-object-without-trailing-lf.bin": "7be574fbce8ce6cdce3ee1a76527f9925bbf06541af2687065a22db4ce6bd814",
    "fixtures/framing/eof-tail/frame-then-unterminated-tail.bin": "097ed30c1a0581d2a471e3905bbba666c00205f51b4f2ae90c3ad50630466107",
    "fixtures/framing/eof-tail/truncated-object-without-trailing-lf.bin": "1de46d2ea83c51a1b509f3330aacfb79210aa8457729b5d2cc14f017ca0b6a6f",
    "fixtures/framing/reject/byte-order-mark--utf8-bom-before-the-object.bin": "26892d9f6e6a39267fd8eac46901d6682371bf1159b59f680779f259d1674f17",
    "fixtures/framing/reject/empty-line--no-bytes-before-lf.bin": "9a16c6d72d8c7472540c61f33c6ab9a52ce703b194e0f1ed6670eaee2c35f88a",
    "fixtures/framing/reject/invalid-utf8--truncated-multibyte-sequence.bin": "55aa8571c8e236422f4ed899d93dae0137272e52333b1af8c06a405ea0de05f0",
    "fixtures/framing/reject/malformed-json--trailing-comma.bin": "7b910f8b148c917f2cda7b64c41b00f08fa82a4df501b16d835ed6e3134b291f",
    "fixtures/framing/reject/malformed-json--unterminated-object.bin": "6e2b1c149f7f54b5530182ca1c0b5cf64df2cdc55fb49b86b4ec26cffd523e40",
    "fixtures/framing/reject/non-finite-number--infinity.bin": "2574473e732b7ee6adf9828ed4fcbfdbfd4fef9fb93b7530ce60af38de70c6ae",
    "fixtures/framing/reject/non-finite-number--nan.bin": "ef529120eade1770ebf30b32a21ec5fc271648b070054701523537cb15b7f475",
    "fixtures/framing/reject/not-an-object--array.bin": "447c28edf2b05be211c69033fd48d6744c0e8927e742640d28a20c8616ef2ca8",
    "fixtures/framing/reject/not-an-object--null-scalar.bin": "96996e499273d812d4eefcba5bafa3bd25085ca3381acc8bfc391677541a5ce9",
    "fixtures/framing/reject/not-an-object--number-scalar.bin": "0295a1421c2b0e9c4991ccf4078498f7633445207c77d14db02485b71a85b565",
    "fixtures/framing/reject/not-an-object--string-scalar.bin": "4094d064bd54ec383e5972f847c5c2e08f3efc9bcc695ab49d219c4f865561ca",
    "fixtures/schema/invalid/method-intake-show-params--unknown-key.json": "020b0f1f752027f3db2b417728f75e0a2cbd2d6cc8a00232c348ae08d3698e17",
    "fixtures/schema/invalid/method-intake-show-result--missing-data.json": "bb31fa14740e806ccd70f442b13e5595bb09092e6ed243a96f1c27ae5e4f2c5d",
    "fixtures/schema/invalid/method-plan-show-params--root-not-a-string.json": "ce29821c4ee68992e6dd1fb2eed997ab0a06ad515d9b6ee108666f61420b9e46",
    "fixtures/schema/invalid/method-plan-show-result--missing-issues.json": "676194ddb07c984db35050c3b7489d9937ae0709d888f8f5a03aa5881496c565",
    "fixtures/schema/invalid/method-scope-show-params--root-empty-string.json": "e067cc6c9f5e4562c500f91513924e59790fe764c508748b6128dedd88d38484",
    "fixtures/schema/invalid/method-scope-show-result--issue-location-wrong-type.json": "25e80aff9846b7274e90d2eb3114e3cd3a02b06e448ea53f3f180e3e89bb59f0",
    "fixtures/schema/invalid/method-session-initialize-params--missing-client-version.json": "3fff5182eb879158d77701e56fc65b35ecce5e846cead4827db6639c6b3beaa3",
    "fixtures/schema/invalid/method-session-initialize-result--missing-methods.json": "a5494b83dc608f8f09faa6b34ad1ff64fd67a8a4e9a5bd38d3075ee2ce7c4d4a",
    "fixtures/schema/invalid/method-workspace-show-params--missing-root.json": "ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356",
    "fixtures/schema/invalid/method-workspace-show-result--ok-not-boolean.json": "ef4d1dc7dd31f11319c4d6cb5097084f2fa84c1eb5671c5c0bbc6d6b1de284b7",
    "fixtures/schema/invalid/method-workspace-validate-params--root-wrong-type.json": "79d5362d93c39dedb67158339b5b2a1a1eab27eab4296dbd6cadf60cf42e57dc",
    "fixtures/schema/invalid/method-workspace-validate-result--issues-not-an-array.json": "4c6aa85b65000d48b835c57794559e9d2db90822b2e24c5d98f24587421538d7",
    "fixtures/schema/invalid/protocol-envelope-request--id-not-a-string.json": "a2c9642d95810071d519221185583493e06fbe408b9ba9cf26f5a042113fc942",
    "fixtures/schema/invalid/protocol-envelope-request--missing-protocol.json": "fec14d620a6e0676b45e60d85d96a7b10ebb61e2f44c01572f6b02f6d16b660a",
    "fixtures/schema/invalid/protocol-envelope-response--id-missing.json": "35d2872830fd4838c5fdb21472e9fe642c9b2a8dda2a66887571c2a468549d76",
    "fixtures/schema/invalid/protocol-envelope-response--result-and-error-both-present.json": "854268ba3b3a66088df34c1f3559972a39925f801bf02ce2fb8c7cf3803a650f",
    "fixtures/schema/invalid/protocol-error--unknown-code.json": "dc15c717c38e9387467d1af78bf751d57aa13a4fb7cec04de5ad6e8efbfb1859",
    "fixtures/schema/invalid/protocol-handshake-result--methods-entry-not-a-string.json": "bf729909ad3c90b26a429771a3e925bdf16198e905136dfdf770e2cd37d31309",
    "fixtures/schema/invalid/protocol-service-result--issue-missing-code.json": "090c56013a22d0600d7627ee6102c0ab847068013c6ba9baad535b8cc77aae6d",
    "fixtures/schema/valid/method-intake-show-params.json": "2583267d4f9a0ffd080f9fcb2761e3c5207d9defaf03e860258759af46afadf3",
    "fixtures/schema/valid/method-intake-show-result.json": "597f20d336a7817bf2e5c103c28c22a203036a966e9fc84fff8cc301f4d832f6",
    "fixtures/schema/valid/method-plan-show-params.json": "2583267d4f9a0ffd080f9fcb2761e3c5207d9defaf03e860258759af46afadf3",
    "fixtures/schema/valid/method-plan-show-result.json": "597f20d336a7817bf2e5c103c28c22a203036a966e9fc84fff8cc301f4d832f6",
    "fixtures/schema/valid/method-scope-show-params.json": "2583267d4f9a0ffd080f9fcb2761e3c5207d9defaf03e860258759af46afadf3",
    "fixtures/schema/valid/method-scope-show-result.json": "597f20d336a7817bf2e5c103c28c22a203036a966e9fc84fff8cc301f4d832f6",
    "fixtures/schema/valid/method-session-initialize-params.json": "dc9fe1374dd066fa71ca94b28731e4ed54b3159c57aeead84208ad00f436b853",
    "fixtures/schema/valid/method-session-initialize-result.json": "cc4b55f6741060af5cb15e16f85c4a59b10a8c79a4f6c10d36b52f2a61a3118d",
    "fixtures/schema/valid/method-workspace-show-params.json": "2583267d4f9a0ffd080f9fcb2761e3c5207d9defaf03e860258759af46afadf3",
    "fixtures/schema/valid/method-workspace-show-result.json": "597f20d336a7817bf2e5c103c28c22a203036a966e9fc84fff8cc301f4d832f6",
    "fixtures/schema/valid/method-workspace-validate-params.json": "2583267d4f9a0ffd080f9fcb2761e3c5207d9defaf03e860258759af46afadf3",
    "fixtures/schema/valid/method-workspace-validate-result.json": "b7f691345219f60487ac08b87106609c495083f17cf51198d952991f6f808496",
    "fixtures/schema/valid/protocol-envelope-request.json": "caa347628e65db3286a54cd17750a009018dc4c51c9d5fbfb3ea31274a9bd434",
    "fixtures/schema/valid/protocol-envelope-response.json": "b2ede978699d3028c1062d5c634ff3783fa2d8973cff03999ec4c96e02919bc0",
    "fixtures/schema/valid/protocol-error.json": "f73a384b208d99ca4728ac64cf236d444af9753edff06848c419e749b04d6331",
    "fixtures/schema/valid/protocol-handshake-result.json": "cc4b55f6741060af5cb15e16f85c4a59b10a8c79a4f6c10d36b52f2a61a3118d",
    "fixtures/schema/valid/protocol-service-result.json": "b7f691345219f60487ac08b87106609c495083f17cf51198d952991f6f808496",
    "schemas/method-intake-show-params.schema.json": "16eaada01c24ed78996533552194a72e9e9ba80a8773931b93ec807c3443a4e4",
    "schemas/method-intake-show-result.schema.json": "3680c7dbe7bdaea4ac4865749382068c0c580410b017038468c38865e2ce503b",
    "schemas/method-plan-show-params.schema.json": "15a80b35f8445790b4a6023b92933fd0633917560306915c14c932f87f37f791",
    "schemas/method-plan-show-result.schema.json": "852bd9174d06aea1d6ffcfb358f4957e293177183aec64fdce3ca68c377dd944",
    "schemas/method-scope-show-params.schema.json": "e8d1b5f7b91002739709d27a536e80a93a4fbb20706a45ea18739539790c93ca",
    "schemas/method-scope-show-result.schema.json": "7e039e8850196d39cb4c651ccb36cd490ba122fed3d1ba08e2f846addd7f596c",
    "schemas/method-session-initialize-params.schema.json": "19861d0e1d1574e6a952d4319156fa914293d0290a15a93958cc7e90e14b6770",
    "schemas/method-session-initialize-result.schema.json": "4b9711a48f98c6289da0d8ebf68a394911c9927342ccfd0220113f189b7372f4",
    "schemas/method-workspace-show-params.schema.json": "38d174b9452e708263160c3fd1cd8f9c1d4b602f4a1a253244401546e01860ac",
    "schemas/method-workspace-show-result.schema.json": "8ef1ebb0de32b638b2078e4bb085dcbe217c77c0d1c651a0a590cf7aac195864",
    "schemas/method-workspace-validate-params.schema.json": "ebcb01e3541d95124dd321344591abd2b8ba9122a4ac897d7a3f4cc2db87d775",
    "schemas/method-workspace-validate-result.schema.json": "99e6b3e0d33705e8b917f601c046195b8146be81b8c0f140b7b8647a447f95ab",
    "schemas/protocol-envelope-request.schema.json": "a5e74e3d1fd04dcfadda1385d210aabc9a83c9e450db96a3d37579ade2276bf2",
    "schemas/protocol-envelope-response.schema.json": "a7b09a37dd1a3ecf1d3688d793aab4aea3e1a2ab972888634b122ba6d9a16c3b",
    "schemas/protocol-error.schema.json": "b8c6059952842e11541791179148c4df7baf357304b079a5d35932aaf81402d2",
    "schemas/protocol-handshake-result.schema.json": "c17c4ae0c20b229cc8d38bcdefed844984139f7c366d7a50a85898fd9e333f8f",
    "schemas/protocol-service-result.schema.json": "7c67e20892629aa2846f2a1c63499be5014f2c3b686775c5f53a8145b0243877",
}


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _protocol_sources() -> dict[str, str]:
    """Every substantive protocol module's source, by module name. The package marker is excluded:
    it holds a docstring and nothing else, and every guard below is about what the *code* does."""
    return {
        module.__name__.rsplit(".", 1)[-1]: Path(module.__file__).read_text(encoding="utf-8")
        for module in PROTOCOL_MODULES
    }


def _docstring_constant_ids(tree: ast.AST) -> set:
    """The `id()` of every string literal that is a module/class/function docstring.

    Same device as `test_m2da_acceptance.py`: the protocol modules legitimately *explain* the
    milestones around them -- `dispatch.py`'s docstring names all seven mutating methods, and
    `server.py`'s explains what M2Db-2 will do with the process -- so every guard below reads the
    AST rather than the raw text. A textual scan would have to be either wrong or silent.
    """
    docstring_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_ids.add(id(body[0].value))
    return docstring_ids


def _executable_string_literals(source: str) -> list[str]:
    """Every string literal that is not a docstring -- i.e. every one the module computes with."""
    tree = ast.parse(source)
    docstring_ids = _docstring_constant_ids(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstring_ids
    ]


def _imports(source: str) -> list[str]:
    """Every fully qualified module an import names, function-local ones included."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append(node.module)
    return found


def _document_section(heading: str) -> str:
    """One `## <heading>` section of the normative document, up to the next horizontal rule.

    Sliced rather than searched whole because several tables in this document have the same column
    shape: the error-code table's first cell is a backticked code, exactly like the method table's
    first cell is a backticked method name.
    """
    text = CONTRACT_DOC.read_text(encoding="utf-8")
    start = text.index(heading)
    end = text.index("\n---", start)
    return text[start:end]


def _documented_method_surface() -> dict[str, str]:
    """The normative document's section 3 method table, as `method -> service`.

    `session.initialize`'s service cell is an em dash: it dispatches onto no application service.
    """
    rows = re.findall(
        r"^\| `([a-z][a-z.]*)` \| ([^|]+?) \|",
        _document_section("## 3. The method surface"),
        re.MULTILINE,
    )
    return {method: service.strip().strip("`") for method, service in rows}


def _record(calls: list[str]):
    """A stand-in application service: records the `root` it was called with, answers success.

    Spelled as a named factory rather than inline in the registry row so the row below reads exactly
    like a real one -- `(module, attribute)` resolved at call time, never a captured callable.
    """

    def service(root: str) -> Result:
        calls.append(root)
        return Result.success({})

    return service


# --------------------------------------------------------------------------
# The method surface: five read-only methods, and not one of the seven mutating ones
# --------------------------------------------------------------------------


def test_the_registry_holds_exactly_the_five_read_only_methods():
    assert set(dispatch.REGISTRY) == set(V1_READ_ONLY_METHODS)
    # Declaration order is the advertised order: the capability list is `tuple(REGISTRY)`, and a
    # client comparing it against the committed handshake fixture is comparing bytes.
    assert tuple(dispatch.REGISTRY) == V1_READ_ONLY_METHODS


def test_session_initialize_is_served_but_never_advertised():
    """It dispatches onto no application service, so it is not a registry row -- and therefore not a
    capability either. A client cannot discover the method it must already have called in order to
    discover anything."""
    assert session.SESSION_INITIALIZE not in dispatch.REGISTRY

    state = session.Session(dispatch.Dispatcher().methods)
    assert session.SESSION_INITIALIZE not in state.handshake_result()["methods"]
    assert state.handshake_result()["methods"] == list(V1_READ_ONLY_METHODS)


@pytest.mark.parametrize("method", M2DC_MUTATING_METHODS + (RENAMED_AWAY_METHOD,))
def test_no_mutating_method_is_reachable_over_the_protocol(method):
    """The seven M2Dc methods, plus the CLI's overloaded `plan.review` -- whose absence is what keeps
    the rename to `plan.show` from silently half-landing."""
    assert method not in dispatch.REGISTRY

    answer = dispatch.Dispatcher().dispatch(session.Call(id="1", method=method, params={}))
    assert answer["error"]["code"] == dispatch.METHOD_UNKNOWN
    assert "result" not in answer


def test_no_mutating_service_function_is_reachable_from_any_registry_row():
    """The other direction, and the stronger one: `method-unknown` for a name proves nothing if some
    *other* name reached `freeze_plan`. Every row's service must be one of the five read-only
    functions the document names."""
    bound = {binding_of(method) for method in dispatch.REGISTRY.values()}

    assert bound == set(EXPECTED_SERVICE_BINDINGS.values())
    for name in ("init_workspace", "repair_workspace", "review_plan", "freeze_plan", "import_"):
        assert not any(name in binding for binding in bound), name


def test_every_method_resolves_to_exactly_one_m2da_service_function():
    """One row, one already-shipped M2Da function, no two rows sharing one. The protocol adds no
    assessment logic and no new application service: every method is a one-to-one call onto a
    function the CLI already reaches."""
    resolved = []
    for name, method in dispatch.REGISTRY.items():
        assert binding_of(method) == EXPECTED_SERVICE_BINDINGS[name]

        module_name, function_name = EXPECTED_SERVICE_BINDINGS[name].split(".")
        expected = getattr(SERVICE_MODULES[module_name], function_name)
        # Resolved through the module attribute at call time, so this really is the function the
        # dispatcher will call -- a registry of bound functions would look identical here and make
        # every spy in the suite silently test a different program.
        assert method.service is expected
        resolved.append(expected)

    assert len({id(fn) for fn in resolved}) == len(V1_READ_ONLY_METHODS)


def test_dispatching_a_method_calls_its_service_exactly_once(monkeypatch):
    """The registry is data; this is the one assertion that the data is actually *used*."""
    for name, binding in EXPECTED_SERVICE_BINDINGS.items():
        module_name, function_name = binding.split(".")
        calls = []

        def spy(root, _calls=calls, *, _name=name):
            _calls.append(root)
            return Result.success({"method": _name})

        monkeypatch.setattr(SERVICE_MODULES[module_name], function_name, spy)
        answer = dispatch.Dispatcher().dispatch(
            session.Call(id="1", method=name, params={"root": "/srv/assessments/ws-0001"})
        )
        monkeypatch.undo()

        assert calls == ["/srv/assessments/ws-0001"], name
        assert answer["result"]["data"] == {"method": name}


def test_a_failed_result_is_a_successful_frame_and_never_a_transport_error(monkeypatch):
    """Section 4's load-bearing distinction, restated at the acceptance level: `ok: false` is a
    legitimate answer about the assessment, not a failure of the call."""
    monkeypatch.setattr(
        scope_service,
        "get_scope_view",
        lambda root: Result.failure(
            Issue(code="scope-unresolved", message="the scope could not be resolved"), data={}
        ),
    )
    answer = dispatch.Dispatcher().dispatch(
        session.Call(id="1", method="scope.show", params={"root": "/srv/assessments/ws-0001"})
    )

    assert "error" not in answer
    assert answer["result"]["ok"] is False
    assert answer["result"]["issues"][0]["code"] == "scope-unresolved"


def test_the_documented_method_surface_and_the_registry_are_the_same_surface():
    """The normative document is the contract. A section 3 table that had drifted from the registry
    would make the contract wrong exactly where a reader is most likely to trust it."""
    documented = _documented_method_surface()

    assert set(documented) == set(V1_READ_ONLY_METHODS) | {session.SESSION_INITIALIZE}
    # The handshake's service cell is an em dash: no application service stands behind it.
    assert documented[session.SESSION_INITIALIZE] == "—"
    assert {
        method: service
        for method, service in documented.items()
        if method != session.SESSION_INITIALIZE
    } == EXPECTED_SERVICE_BINDINGS


def test_the_document_lists_every_mutating_method_as_deferred_and_none_as_reachable():
    section = _document_section("## 3. The method surface")

    for method in M2DC_MUTATING_METHODS:
        assert method in section, method
        assert method not in dispatch.REGISTRY


# --------------------------------------------------------------------------
# The error model: ten codes, produced by three modules, closed within the major version
# --------------------------------------------------------------------------


def test_the_ten_transport_error_codes_are_exactly_the_schemas_closed_set():
    """The contract, the schema and the code agree on one closed set. Assembled from the layers'
    own constants rather than restated, so a code added to a layer without a schema entry -- or the
    reverse -- fails here."""
    produced = (
        set(framing.WIRE_CODES_BY_REASON.values())
        | set(session.SESSION_ERROR_CODES)
        | set(dispatch.DISPATCH_ERROR_CODES)
    )
    schema_codes = set(session.load_schema("protocol-error")["properties"]["code"]["enum"])

    assert produced == V1_ERROR_CODES
    assert schema_codes == V1_ERROR_CODES


def test_the_server_loop_defines_no_error_code_of_its_own():
    """`server.py` writes frames the three layers below it built. A code minted in the loop would be
    an eleventh one no schema, no document and no client knew about."""
    literals = set(_executable_string_literals(_protocol_sources()["server"]))

    assert literals & V1_ERROR_CODES == set()


# --------------------------------------------------------------------------
# Extensibility rules 1, 2, 3 and 6 -- properties of the schemas and the registry
# --------------------------------------------------------------------------


def test_rule_1_no_module_but_the_registry_matches_on_a_method_name():
    """Rule 1 read through the code rather than through the schemas (which
    `test_protocol_contract.py` covers): the envelope never names a method, and neither does any
    module except the one row-holding registry. A second list of the five -- in the session, in the
    loop, in a validator -- would be a second method registry, and rule 6 would already be broken
    before the sixth method arrived."""
    offenders = {}
    for name, source in _protocol_sources().items():
        if name == "dispatch":
            continue
        found = sorted(
            {
                method
                for method in V1_READ_ONLY_METHODS
                for literal in _executable_string_literals(source)
                if method in literal
            }
        )
        if found:
            offenders[name] = found

    assert offenders == {}
    # Non-vacuity: the scan really does see method names where they legitimately are.
    dispatch_literals = _executable_string_literals(_protocol_sources()["dispatch"])
    assert set(V1_READ_ONLY_METHODS) <= set(dispatch_literals)


def test_rule_2_a_per_method_schema_is_named_only_by_its_registry_row():
    """Rule 2: the dispatcher selects a method's schemas *after* reading `method`. Nothing else --
    no envelope, no session check, no loop -- may name a `method-*` schema, or the selection would
    have a second, competing route."""
    for name, source in _protocol_sources().items():
        naming = [
            literal
            for literal in _executable_string_literals(source)
            if literal.startswith("method-") and literal != "method-unknown"
        ]
        if name == "dispatch":
            continue
        # `session.py` legitimately names the one schema it validates itself.
        allowed = {"method-session-initialize-params"} if name == "session" else set()
        assert set(naming) <= allowed, (name, naming)

    declared = {method.params_schema for method in dispatch.REGISTRY.values()} | {
        method.result_schema for method in dispatch.REGISTRY.values()
    }
    assert len(declared) == 2 * len(V1_READ_ONLY_METHODS)
    for stem in declared:
        # A row naming a schema with no file behind it is a validation that silently passes.
        assert session.load_schema(stem)["$id"].endswith(f":{stem}:v1")


def test_rule_3_the_advertised_capability_list_is_the_registrys_keys_and_nothing_else():
    """Rule 3 in the code: the handshake advertises what the dispatcher can serve. `Session` is
    *told* its capability list -- a list spelled in `session.py` would be a second method registry."""
    dispatcher = dispatch.Dispatcher()
    state = session.Session(dispatcher.methods)

    assert state.handshake_result()["methods"] == list(dispatcher.methods)
    # And it follows the registry rather than a constant: a dispatcher built over a different
    # registry advertises that one.
    narrowed = dispatch.Dispatcher({"scope.show": dispatch.REGISTRY["scope.show"]})
    assert session.Session(narrowed.methods).handshake_result()["methods"] == ["scope.show"]


def test_rule_6_a_sixth_method_is_one_registry_row_and_no_edit_to_any_frozen_file():
    """Rule 6, proven against the *running* server rather than only against the schemas: a method
    registered in a copy of the registry is served -- handshake-advertised, params-validated,
    dispatched -- with every committed schema and every committed module untouched.

    The one thing a sixth method may not do is reuse a fifth's contract, so it brings its own params
    schema; here the frozen `method-plan-show-params` stands in for a file M2Dc will commit.
    """
    digests_before = {relative: digest_of(path) for relative, path in frozen_files().items()}

    calls = []
    sixth = dispatch.Method(
        name="plan.freeze",
        params_schema="method-plan-show-params",
        module=type(
            "_service",
            (),
            {"freeze_plan": staticmethod(_record(calls))},
        ),
        function="freeze_plan",
        result_schema="method-plan-show-result",
    )
    extended = dispatch.Dispatcher({**dispatch.REGISTRY, sixth.name: sixth})
    state = session.Session(extended.methods)

    assert state.handshake_result()["methods"][-1] == "plan.freeze"
    answer = extended.dispatch(
        session.Call(id="1", method="plan.freeze", params={"root": "/srv/assessments/ws-0001"})
    )
    assert answer["result"]["ok"] is True
    assert calls == ["/srv/assessments/ws-0001"]
    # Its params are still validated by its own schema, not waved through.
    refused = extended.dispatch(session.Call(id="2", method="plan.freeze", params={}))
    assert refused["error"]["code"] == dispatch.PARAMS_INVALID

    # And the frozen corpus was not touched to make any of that work.
    assert {
        relative: digest_of(path) for relative, path in frozen_files().items()
    } == digests_before
    # The real registry is unchanged: extending a copy must not extend the surface this server
    # actually offers.
    assert "plan.freeze" not in dispatch.REGISTRY


# --------------------------------------------------------------------------
# The freeze: byte stability and fixture completeness
# --------------------------------------------------------------------------


def test_every_frozen_schema_and_fixture_is_byte_stable():
    """The freeze rule, as bytes. An edit to a frozen artifact must fail a test rather than ship."""
    on_disk = {relative: digest_of(path) for relative, path in frozen_files().items()}

    assert on_disk == FROZEN_DIGESTS


def test_the_frozen_digest_set_and_the_packaging_inventories_describe_the_same_files():
    """Two declarations of one corpus, asserted equal rather than maintained in parallel: the
    packaging inventory decides what ships in the wheel, the digest set decides what may change."""
    schemas = {
        relative.split("/", 1)[1] for relative in FROZEN_DIGESTS if relative.startswith("schemas/")
    }
    fixtures = {relative for relative in FROZEN_DIGESTS if relative.startswith("fixtures/")}

    assert schemas == _wheel_inventory.EXPECTED_PROTOCOL_SCHEMAS
    assert fixtures == _wheel_inventory.EXPECTED_PROTOCOL_FIXTURES
    assert len(FROZEN_DIGESTS) == len(schemas) + len(fixtures)


@pytest.mark.parametrize("category", FIXTURE_CATEGORIES)
def test_every_committed_fixture_category_is_populated(category):
    """v1 cannot be frozen with a declared part of the contract missing. Each category answers a
    different question -- validates / fails / decodes / is refused *specifically* / is silence -- so
    an empty one is a contract claim with no evidence behind it."""
    directory = FIXTURES_DIR / category
    assert directory.is_dir(), directory

    present = [path for path in directory.iterdir() if path.is_file()]
    assert present != [], category


def test_the_fixture_categories_account_for_every_committed_fixture():
    """The other direction: no fixture lives outside the five declared categories, so a sixth
    category cannot appear without being declared here and in the document's section 7."""
    categorized = {
        relative
        for category in FIXTURE_CATEGORIES
        for relative in FROZEN_DIGESTS
        if relative.startswith(f"fixtures/{category}/")
    }
    all_fixtures = {relative for relative in FROZEN_DIGESTS if relative.startswith("fixtures/")}

    assert categorized == all_fixtures


def test_the_oversized_frame_case_is_generated_and_never_committed():
    """A >16 MiB file would be paid for by every clone forever to test a length comparison. Both
    languages generate it instead -- and the cap itself is a committed constant, so the two agree on
    the number without agreeing on a file."""
    assert framing.MAX_FRAME_BYTES == 16 * 1024 * 1024
    oversized = [
        relative for relative, path in frozen_files().items() if path.stat().st_size > 65536
    ]
    assert oversized == []


# --------------------------------------------------------------------------
# The boundaries M2Db-1 promised not to cross
# --------------------------------------------------------------------------


def test_the_protocol_declared_no_new_runtime_dependency():
    """Python: **none new**. Framing, dispatch and lifecycle are standard library; validation reuses
    the already-pinned `jsonschema`."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    declared = re.search(r"^dependencies\s*=\s*\[(.*?)\]", pyproject, re.MULTILINE | re.DOTALL)

    assert declared is not None
    names = {
        match.group(1).lower() for match in re.finditer(r'"([A-Za-z0-9._-]+)', declared.group(1))
    }
    assert names == {"pyyaml", "jsonschema", "referencing", "rfc3339-validator"}


def test_the_protocol_package_imports_nothing_outside_tools_and_the_standard_library():
    roots = {
        imported.split(".", 1)[0]
        for source in _protocol_sources().values()
        for imported in _imports(source)
    }

    assert roots <= ALLOWED_PROTOCOL_IMPORT_ROOTS, sorted(roots - ALLOWED_PROTOCOL_IMPORT_ROOTS)
    assert roots - ALLOWED_NON_STDLIB_ROOTS <= ALLOWED_PROTOCOL_IMPORT_ROOTS
    # Non-vacuity: the walk really did see the imports it is judging.
    assert {"tools", "json", "typing"} <= roots
    # No transport machinery beyond a pipe: v1 has no listener, and adding one is a new contract.
    for banned in ("socket", "socketserver", "http", "asyncio", "threading", "queue", "subprocess"):
        assert banned not in roots, banned


def test_no_protocol_module_reaches_into_the_assessment_core():
    """ "No assessment logic in the protocol package", enforced at its only possible entry point.

    The protocol is a transport. It may reach the M2Da application services and the DTOs they are
    typed in terms of; the deterministic core behind them -- the resolver, the schema layer, the
    planner, the catalogs -- is what those services exist to encapsulate, and a wire contract that
    reached past them would be a second front end to the assessment rather than a transport for the
    first one.
    """
    offenders = {}
    for name, source in _protocol_sources().items():
        outside = sorted(
            imported
            for imported in _imports(source)
            if imported.startswith("tools") and imported not in ALLOWED_TOOLS_IMPORTS
        )
        if outside:
            offenders[name] = outside

    assert offenders == {}


def test_no_protocol_module_reads_a_catalog_or_an_assessment_schema():
    """The same claim from the data side: no protocol module names a catalog, a vocabulary or an
    assessment schema. Its own schemas are `protocol-*`/`method-*` under its own `$id` namespace."""
    for name, source in _protocol_sources().items():
        for literal in _executable_string_literals(source):
            lowered = literal.lower()
            for token in (
                "catalog",
                "vocabulary",
                "criteria.yaml",
                "assessment-plan",
                "sut-profile",
            ):
                assert token not in lowered, (name, literal)
            assert "xavet:assessment:" not in lowered, (name, literal)


def test_no_protocol_module_reaches_into_a_later_milestones_scope():
    """M2Db-2's extension shell and M2Dc's packaging/trust/deployment concepts are absent from the
    protocol layer -- which is an editor-agnostic wire contract, and stays one. Read from the AST,
    because the module docstrings legitimately explain what those milestones will add."""
    hits = {}
    for name, source in _protocol_sources().items():
        literals = [literal.lower() for literal in _executable_string_literals(source)]
        identifiers = [identifier.lower() for identifier in _identifiers(source)]
        found = sorted(
            {
                token
                for token in OUT_OF_SCOPE_TOKENS
                if any(token in literal for literal in literals)
                or any(token in identifier for identifier in identifiers)
            }
        )
        if found:
            hits[name] = found

    assert hits == {}


def test_the_protocol_package_holds_exactly_the_declared_modules():
    """No module arrived without being declared, and none was declared without arriving."""
    on_disk = {
        str(path.relative_to(REPO_ROOT)).replace("\\", "/")
        for path in sorted(PROTOCOL_DIR.rglob("*.py"))
    }

    assert on_disk == (
        _wheel_inventory.EXPECTED_PROTOCOL_MODULES
        | _wheel_inventory.EXPECTED_PROTOCOL_PACKAGE_MARKERS
    )
    assert _wheel_inventory.EXPECTED_PROTOCOL_MODULES <= _wheel_inventory.REQUIRED_MODULES


def test_the_service_entry_point_is_registered_beside_the_cli():
    """Two front ends over one set of services, both installed."""
    assert _wheel_inventory.EXPECTED_CONSOLE_SCRIPTS == {
        "xavet": "tools.assessment.workbench.cli.main:main",
        "xavet-service": "tools.assessment.workbench.protocol.server:main",
    }
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for name, target in _wheel_inventory.EXPECTED_CONSOLE_SCRIPTS.items():
        assert f'{name} = "{target}"' in pyproject


# --------------------------------------------------------------------------
# The freeze itself, and the half of it that is not written in Python
# --------------------------------------------------------------------------


def test_the_normative_document_is_frozen_and_records_the_freeze_rule():
    document = CONTRACT_DOC.read_text(encoding="utf-8")

    assert "**Status: v1 frozen.**" in document
    assert "**Status: v1 candidate.**" not in document
    assert "### The freeze rule" in document
    # The four clauses the rule has to carry to be a rule rather than a label.
    for clause in ("byte-stable", "`xavet/2`", "additive", "immutable"):
        assert clause in document, clause


def test_the_package_readme_agrees_with_the_documents_status():
    """Two files carrying a status is one file too many unless they are asserted equal."""
    readme = (PROTOCOL_DIR / "README.md").read_text(encoding="utf-8")

    assert "**Status: v1 frozen.**" in readme
    assert "v1 candidate" not in readme


def test_the_client_side_acceptance_suite_exists_and_owns_rules_4_and_5():
    """The one thing this module says about TypeScript behaviour, and deliberately the only one: a
    Python test cannot prove a client ignores an unknown capability without running Node, and
    pretending otherwise would fake an acceptance claim across a language boundary. What is
    checkable from here is that the suite which *does* prove it is present and names its subject."""
    assert CLIENT_ACCEPTANCE_SUITE.is_file(), CLIENT_ACCEPTANCE_SUITE

    source = CLIENT_ACCEPTANCE_SUITE.read_text(encoding="utf-8")
    assert "rule 4" in source
    assert "rule 5" in source
    # And it is wired into the suite the `vscode` CI job runs -- a unit test, needing nothing but
    # Node, rather than a file nothing executes.
    package = (REPO_ROOT / "clients" / "vscode" / "package.json").read_text(encoding="utf-8")
    assert "out/test/unit/**/*.test.js" in package


def test_the_documented_error_precedence_is_the_order_the_session_applies():
    """Section 4.2 exists because the order is contract-visible whenever a frame is wrong twice over.
    The one place the precedence departs from section 4.1's table order -- the version gate running
    before envelope validation -- is asserted against the running code, so the document and the
    server cannot drift apart on it."""
    section = _document_section("### 4.2 The table lists codes")
    assert "version gate runs before the envelope is validated" in section

    state = session.Session(dispatch.Dispatcher().methods)
    # Wrong in two ways at once: an unsupported version *and* an envelope with no `method`.
    outcome = state.accept({"protocol": "xavet/2", "id": "1"})
    assert outcome.response["error"]["code"] == session.PROTOCOL_VERSION_UNSUPPORTED

    # ...but a *missing* `protocol` is `request-invalid`: there is no version to be unsupported.
    outcome = state.accept({"id": "1", "method": "scope.show", "params": {}})
    assert outcome.response["error"]["code"] == session.REQUEST_INVALID


def test_the_document_states_what_a_client_does_with_a_frame_it_cannot_speak():
    """The mirror of `protocol-version-unsupported`. The server's obligation was written down from
    the start; the client's was settled in the TypeScript implementation and is stated here before
    the freeze, so a third implementation reads it rather than re-deciding it."""
    section = _document_section("### 6.1 What a client does")

    assert "fails the session" in section
    assert "protocol_version" in section  # explicitly *not* a second gate
    assert "carried through" in section  # an unrecognized code is never swallowed


def test_the_document_states_the_path_resolution_difference_between_the_two_front_ends():
    """A real, observable difference between the CLI and the protocol: `xavet` resolves
    `-w/--workspace`, the protocol resolves nothing. Undocumented, it reads as a bug in whichever
    front end the reader met second."""
    section = _document_section("### 3.2 The two front ends resolve paths differently")

    assert "Path.resolve()" in section
    assert "resolves **nothing**" in section
    # And the claim about the CLI is true, not merely written down.
    cli_main = (REPO_ROOT / "tools" / "assessment" / "workbench" / "cli" / "main.py").read_text(
        encoding="utf-8"
    )
    assert "_filesystem.resolve(args.workspace)" in cli_main
    for source in _protocol_sources().values():
        assert ".resolve()" not in source


def test_the_documented_absolute_root_is_a_client_obligation_and_is_not_enforced(
    tmp_path, monkeypatch
):
    """`root` is documented as an *absolute* filesystem path, and nothing enforces that: the schema
    requires a non-empty string and no more, and the dispatcher adds no check. That is a gap only
    while it is unwritten -- v1 cannot start refusing an input it already answers (freeze rule 5),
    and narrowing a schema would move a pinned digest -- so the behaviour is pinned here as
    *unenforced* and stated in section 3.2, where a client reads it before it sends a relative path
    and gets an answer about a directory it never named.
    """
    for method in V1_READ_ONLY_METHODS:
        stem = method.replace(".", "-")
        schema = json.loads((SCHEMAS_DIR / f"method-{stem}-params.schema.json").read_text("utf-8"))
        root = schema["properties"]["root"]
        # The whole of the constraint: a non-empty string. No `pattern`, no `format`, nothing that
        # could express absoluteness -- and the word itself lives only in the prose.
        assert set(root) == {"type", "minLength", "description"}, method
        assert (root["type"], root["minLength"]) == ("string", 1), method
        assert "absolute" in root["description"], method

    # And the running server agrees with the schema rather than with the prose: a relative root is
    # answered, resolved by the process's own working directory, and echoed back exactly as written.
    root = tmp_path / "ws"
    root.mkdir()
    assert workspace.init_workspace(root, actor="acceptance").ok
    monkeypatch.chdir(tmp_path)

    response = dispatch.Dispatcher().dispatch(
        session.Call(id="1", method="workspace.show", params={"root": "ws"})
    )
    assert "error" not in response, "refusing a relative root would be the one change v1 forbids"
    assert response["result"]["ok"] is True
    assert response["result"]["data"]["root"] == "ws"

    section = _document_section("### 3.2 The two front ends resolve paths differently")
    assert "client obligation" in section
    assert "relative" in section


def test_the_response_envelope_permits_an_empty_id_that_no_conformant_server_emits():
    """The second documented asymmetry after section 3.2's, and the same treatment for the same
    reason. The *request* envelope makes `id` `minLength: 1`; the *response* envelope types it
    `["string","null"]` and stops, so `{"id":""}` is schema-valid on the way back -- and useless at
    both ends: `usable_id` maps an empty id to `None`, which serializes as `null` and never as `""`,
    and a client that had chosen `""` for a request would have sent a frame the request envelope
    rejects, so nothing is ever waiting on one. Tightening the response envelope would edit a frozen
    schema and move a pinned digest (freeze rules 1 and 2) in order to refuse a frame nothing
    produces, so the behaviour is pinned here and stated in section 2 instead. `xavet/2` adds the
    `minLength`.
    """
    request_envelope = json.loads(
        (SCHEMAS_DIR / "protocol-envelope-request.schema.json").read_text("utf-8")
    )
    response_envelope = json.loads(
        (SCHEMAS_DIR / "protocol-envelope-response.schema.json").read_text("utf-8")
    )

    # The asymmetry itself, read out of the committed files rather than restated.
    assert request_envelope["properties"]["id"]["minLength"] == 1
    assert "minLength" not in response_envelope["properties"]["id"]
    assert response_envelope["properties"]["id"]["type"] == ["string", "null"]

    # So the schema really does admit the frame. This is the gap, stated as an assertion.
    empty = {"protocol": session.PROTOCOL_TOKEN, "id": "", "result": {"ok": True}}
    assert session.first_violation("protocol-envelope-response", empty) is None

    # And the reference server cannot produce it. Two independent reasons, both asserted: the id
    # rule maps "" to `None`...
    assert session.usable_id({"id": ""}) is None
    assert (
        json.loads(framing.encode_frame(session.error_frame(None, "frame-invalid", "x")))["id"]
        is None
    )

    # ...and a *request* carrying one is refused by the envelope, under an answer echoing `null`.
    outcome = session.Session(V1_READ_ONLY_METHODS).accept(
        {
            "protocol": session.PROTOCOL_TOKEN,
            "id": "",
            "method": "workspace.show",
            "params": {"root": "/abs/ws"},
        }
    )
    assert outcome.call is None
    assert outcome.response["id"] is None
    assert outcome.response["error"]["code"] == "request-invalid"

    section = " ".join(_document_section("## 2. Message shapes").split())
    assert "does not repeat the request envelope's `minLength: 1`" in section
    assert "no conformant server emits it" in section.lower()
    assert "`xavet/2`" in section


def test_the_document_states_that_a_number_survives_the_wire_but_not_the_client():
    """The third documented asymmetry, and the only one *between the two implementations*.

    A JSON number has no width limit and this server emits one exactly; `JSON.parse` in the
    reference client reads every number into a double, so `9007199254740993` arrives as
    `9007199254740992` with neither side in error (RFC 8259 §6 permits both). It matters because
    `data` is the service's own tree carried verbatim, and workspace content is untrusted -- so the
    divergence is reachable rather than theoretical, which is why it is written down and pinned on
    both sides instead of left for a workspace to teach a client. Constraining `data` would edit a
    frozen schema, move a pinned digest, and refuse content v1 already answers; `xavet/2` is where a
    numeric field gets a range or a string spelling.

    The behaviour itself is pinned where each half can be run:
    `tools/assessment/tests/test_protocol_framing.py` for the exact digits this server emits, and
    `clients/vscode/src/test/unit/framing.test.ts` for what the client reads back.
    """
    # The gap, read out of the frozen files rather than restated: `data` carries no type at all...
    service_result = json.loads(
        (SCHEMAS_DIR / "protocol-service-result.schema.json").read_text("utf-8")
    )
    assert set(service_result["properties"]["data"]) == {"description"}

    # ...and the SUT-derived content `plan.show` carries through it types its nodes as *any* value.
    payload_schema = json.loads(
        (
            REPO_ROOT / "tools" / "assessment" / "schemas" / "reference-input-payload.schema.json"
        ).read_text("utf-8")
    )
    assert payload_schema["$defs"]["entry"]["properties"]["nodes"]["items"] == {}

    section = " ".join(_document_section("### 1.2 A number is carried exactly").split())
    assert "9007199254740993" in section and "9007199254740992" in section
    # Both reachable paths named, so a reader does not have to take "reachable" on faith.
    assert "`workspace.show` → `last_operation.detail`" in section
    assert "`plan.show` →" in section
    assert "`xavet/2`" in section


def test_the_document_states_how_deeply_a_client_validates_a_response():
    """The client's response reading is looser than the closed schemas -- `unevaluatedProperties:
    false` on the response, error and handshake-result schemas, and no unknown-property check in
    `client.ts`. That is a decision, and section 6.1 now records it rather than leaving a reader to
    infer it from an absence: a client checks what it acts on and ignores what it does not, because
    the only enforcement worth doing is the kind that would change an answer. The schema corpus and
    its fixtures are the conformance authority; the client is not. The reference client's actual
    behaviour is proven in `clients/vscode/src/test/unit/client.test.ts`, where a client can be run.
    """
    for name in (
        "protocol-envelope-response",
        "protocol-error",
        "protocol-handshake-result",
    ):
        schema = json.loads((SCHEMAS_DIR / f"{name}.schema.json").read_text("utf-8"))
        assert schema["unevaluatedProperties"] is False, name

    section = " ".join(_document_section("### 6.1 What a client does").split())
    assert "validates what it acts on, and ignores what it does not" in section
    assert "not obliged to enforce that" in section
    assert "conformance authority is the schema corpus" in section


def test_the_document_states_that_a_timed_out_handshake_is_fatal_to_the_session():
    """The client-side deadline is client policy, but its interaction with the handshake is
    contract-visible: the server's state machine advances on the frame it read, so a client that
    gave up waiting has no move left that is not refused -- `handshake-duplicate` for a retry,
    `handshake-required` for a method. Section 6.1 says so, and the TypeScript suite proves the
    reference client does it; a Python test asserting the behaviour would be faking a claim across
    the language boundary."""
    section = _document_section("### 6.1 What a client does")

    assert "`session.initialize` is the one request a deadline cannot leave retryable" in section
    assert "handshake-duplicate" in section
    assert "fatal to the session" in section


def test_the_document_states_which_failed_handshakes_a_client_may_retry():
    """The general form of the rule above, which the deadline is only one route into: once the
    `session.initialize` frame is written, *only a refusal* leaves the session retryable. The
    document has to say this rather than leave each client to rediscover it, because the two
    directions fail differently and both are expensive -- a client that retries an unreadable
    handshake answer meets `handshake-duplicate` and loses the connection it was trying to save,
    and a client that fails the session on a `params-invalid` refusal throws away a connection the
    server is still willing to negotiate. The reference client's behaviour is proven in
    `clients/vscode/src/test/unit/`, where a client can actually be run; what is pinned here is
    that the obligation is written down for the third implementation."""
    # Collapsed for the same reason the test below collapses: these are claims, not line breaks.
    section = " ".join(_document_section("### 6.1 What a client does").split())

    assert "only a refusal leaves the session retryable" in section
    # Both sides of the line, so the rule cannot be softened to "everything after a write is fatal"
    # -- which would refuse the `params-invalid` recovery section 4.2 exists to keep open.
    assert "keeps the `params-invalid` recovery open" in section
    assert "before* the frame reaches the transport" in section
    # And the reason the test is "not refused" rather than "not answered".
    assert "cannot classify what came back" in section


def test_the_document_bounds_the_retry_a_refused_handshake_keeps_open():
    """The rule above is "only a refusal is retryable", and a refusal that repeats has to end
    somewhere: a peer answering a *first* `session.initialize` with `handshake-duplicate` is
    refusing something section 4.2 says it cannot refuse, and a client that read every refusal as
    retryable would answer it with a retry forever while every method call was refused locally --
    the state the bullet above forbids. So the document bounds it at one, and bounds it by *count*
    rather than by code, because the same section obliges a client to carry an unrecognized code
    through rather than judge it. Both halves are pinned: a client that decided retryability by
    reading codes would be keeping a second copy of the section 4.1 vocabulary, and that is the
    thing extensibility rule 5 exists to prevent."""
    # Collapsed, because these claims are longer than the document's wrap and a test that pinned
    # where the lines happen to break would fail on a reflow that changed nothing.
    section = " ".join(_document_section("### 6.1 What a client does").split())

    assert "only a refusal leaves the session retryable — and only the first one" in section
    assert (
        "a second refused `session.initialize` on the same connection **fails the session**"
        in section
    )
    assert "The bound is a **count**, not a code test" in section


def test_the_frozen_contract_is_three_artifacts_and_all_three_are_present():
    """ "A JSON Schema alone cannot freeze this contract": what is frozen is the document, the schemas
    plus fixtures, and the lifecycle/conformance tests in both languages."""
    tests_dir = REPO_ROOT / "tools" / "assessment" / "tests"
    client_tests = REPO_ROOT / "clients" / "vscode" / "src" / "test"

    assert CONTRACT_DOC.is_file()
    assert len(frozen_files()) == len(FROZEN_DIGESTS)
    for name in ("framing", "session", "dispatch", "server", "contract"):
        assert (tests_dir / f"test_protocol_{name}.py").is_file(), name
    for relative in ("unit/framing.test.ts", "unit/client.test.ts", "e2e/service.e2e.test.ts"):
        assert (client_tests / relative).is_file(), relative


# --------------------------------------------------------------------------
# Non-vacuity: every guard above must still reject its own violation
# --------------------------------------------------------------------------


def _hits(sources: dict[str, str], tokens: Iterable[str]) -> dict[str, list[str]]:
    """The out-of-scope scan, extracted so it can be run against a deliberate violation."""
    found: dict[str, list[str]] = {}
    for name, source in sources.items():
        literals = [literal.lower() for literal in _executable_string_literals(source)]
        identifiers = [identifier.lower() for identifier in _identifiers(source)]
        matched = sorted(
            {
                token
                for token in tokens
                if any(token in literal for literal in literals)
                or any(token in identifier for identifier in identifiers)
            }
        )
        if matched:
            found[name] = matched
    return found


def test_the_out_of_scope_scan_still_rejects_a_synthetic_violation():
    """With the real package clean, the assertion above cannot on its own distinguish a working
    guard from one that stopped looking."""
    assert _hits({"synthetic": 'API = "vscode"\n'}, OUT_OF_SCOPE_TOKENS) == {
        "synthetic": ["vscode"]
    }
    assert _hits({"synthetic": "def open_vsix_bundle():\n    pass\n"}, OUT_OF_SCOPE_TOKENS) == {
        "synthetic": ["vsix"]
    }
    # ...and still ignores a docstring, which is the whole reason the scan is AST-based.
    assert (
        _hits({"synthetic": '"""M2Db-2 adds the vscode extension shell."""\n'}, OUT_OF_SCOPE_TOKENS)
        == {}
    )


def test_the_assessment_core_import_guard_still_rejects_a_synthetic_violation():
    synthetic = "from tools.assessment import resolver\n"
    outside = [
        imported
        for imported in _imports(synthetic)
        if imported.startswith("tools") and imported not in ALLOWED_TOOLS_IMPORTS
    ]

    assert outside == ["tools.assessment"]


def test_the_byte_stability_guard_still_rejects_a_synthetic_edit(tmp_path):
    original = (SCHEMAS_DIR / "protocol-envelope-request.schema.json").read_bytes()
    edited = tmp_path / "protocol-envelope-request.schema.json"
    edited.write_bytes(original + b"\n")

    assert digest_of(edited) != FROZEN_DIGESTS["schemas/protocol-envelope-request.schema.json"]


def test_the_method_surface_parser_reads_a_real_table():
    """Non-vacuity for the document/registry comparison: a regex that matched nothing would make
    both sides agree on the empty set."""
    documented = _documented_method_surface()

    assert len(documented) == 6
    assert documented["scope.show"] == "scope_service.get_scope_view"


def test_the_frozen_digests_are_real_sha256_hex_digests():
    """A typo'd or truncated digest would still compare equal to itself if the guard only compared
    the dict to a recomputation of the same shape."""
    assert len(FROZEN_DIGESTS) == 77
    for relative, digest in FROZEN_DIGESTS.items():
        assert re.fullmatch(r"[0-9a-f]{64}", digest), relative
