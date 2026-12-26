"""The protocol contract's schemas, conformance fixtures and conventions (M2Db-1).

The normative document is `docs/assessor-workbench-protocol.md`; this module is the half of it a
machine can check. It asserts four separable things:

1. **Conformance.** Every `fixtures/schema/valid/` document validates against the schema named by its
   filename, and every `fixtures/schema/invalid/` document *fails* against it -- **for the reason its
   name claims**, matched against the offending validator keyword and instance location rather than
   merely "some error occurred". Without that second half a fixture can drift into failing
   incidentally (a typo'd key, a stray comma) and keep the suite green while testing nothing. Every
   schema is covered by at least one of each, so a schema added later cannot ship unexercised.

2. **Identity.** Every `$id` is `tag:tarandevich.org,2026:xavet:protocol:<own filename stem>:v1` --
   exact equality against the filename, as on the assessment side -- and **no protocol schema reaches
   the assessment offline registry**. That namespace is auto-registered by
   `resolver.build_registry()`, feeds frozen assessment bundles and participates in their hashes, and
   forbids JSON Schema `enum` outside `catalog/vocabulary.yaml`. The protocol is a normative
   *interface* contract, not a normative *assessment* artifact, and `enum` is exactly what its closed
   transport-error code set needs.

3. **Extensibility rules 1, 2, 3 and 6** (`docs/assessor-workbench-protocol.md` section 5). These are
   properties of the *schemas and the registry*, so they are checkable here; rules 4 and 5 are
   properties of the *client* and are asserted in TypeScript, never faked from Python. The load-
   bearing one is rule 1: the envelope validates only the common frame shape and never enumerates,
   `$ref`s or `oneOf`s over the methods that happen to exist today. A `oneOf` naming the five current
   methods would have to be edited for the sixth -- precisely the incompatibility the model exists to
   prevent -- so a **hypothetical sixth method** is validated against the committed schemas here,
   proving rule 6 now rather than discovering it broken in M2Dc.

4. **Declaration.** The schemas and fixtures on disk are exactly `EXPECTED_PROTOCOL_SCHEMAS` and
   `EXPECTED_PROTOCOL_FIXTURES`, and the package is registered for distribution. `pyproject.toml`
   uses an explicit `packages` list and explicit `package-data` globs, so an unregistered package is
   silently absent from the wheel however many modules it holds, and an unlisted data glob silently
   drops every schema the server needs at runtime.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from tools.assessment import resolver
from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._protocol_fixtures import (
    FIXTURES_DIR,
    PROTOCOL_DIR,
    REPO_ROOT,
    SCHEMA_FILE_SUFFIX,
    SCHEMAS_DIR,
)

VALID_FIXTURES_DIR = FIXTURES_DIR / "schema" / "valid"
INVALID_FIXTURES_DIR = FIXTURES_DIR / "schema" / "invalid"

#: The protocol's own `$id` namespace. Deliberately **not**
#: `tag:tarandevich.org,2026:xavet:assessment:` -- see this module's docstring, point 2.
PROJECT_ID_PREFIX = "tag:tarandevich.org,2026:xavet:"
PROTOCOL_ID_PREFIX = f"{PROJECT_ID_PREFIX}protocol:"
ASSESSMENT_ID_PREFIX = f"{PROJECT_ID_PREFIX}assessment:"
PROTOCOL_ID_PATTERN = re.compile(rf"^{re.escape(PROTOCOL_ID_PREFIX)}[a-z0-9-]+:v\d+$")

#: The wire contract's major version, on every frame in both directions.
PROTOCOL_VERSION_TOKEN = "xavet/1"

#: The v1.0 method surface: the five read-only methods **plus the handshake**. Deliberately a wider
#: set than the `V1_READ_ONLY_METHODS` the other protocol suites restate -- which is why it carries a
#: different name: `session.initialize` is a method the envelope must validate, and is exactly not an
#: advertised capability.
V1_METHOD_SURFACE = (
    "session.initialize",
    "workspace.show",
    "workspace.validate",
    "intake.show",
    "scope.show",
    "plan.show",
)

#: The seven mutating methods M2Dc adds **additively** under `xavet/1`. Named here so the
#: sixth-method proof uses a real future name rather than a placeholder that could accidentally be
#: shaped unlike anything that will really arrive -- note `intake.import-profile` carries a hyphen
#: and `plan.review.confirm` a second dot.
FUTURE_METHODS = (
    "workspace.init",
    "workspace.repair",
    "intake.import-profile",
    "intake.import-reference",
    "plan.build",
    "plan.review.confirm",
    "plan.freeze",
)

#: Where a subschema is `"type": "object"` and deliberately **open**, by (schema stem, JSON pointer).
#: Both are the same decision seen from the two ends of the wire: the envelope validates the common
#: frame shape and stops, and the per-method schema -- reached only through the dispatcher's registry
#: -- is what closes the payload. Closing them here would be the envelope constraining a method, i.e.
#: extensibility rule 1 violated by the back door.
OPEN_OBJECT_SUBSCHEMAS = {
    ("protocol-envelope-request", "/properties/params"),
    ("protocol-envelope-response", "/properties/result"),
}

#: Every `fixtures/schema/invalid/` fixture, with the failure it is *supposed* to provoke:
#: the JSON Schema keyword that must report it, and a token that must appear in that error's message
#: or in the instance location it points at. A fixture that started failing for some other reason --
#: the classic way a negative fixture rots -- fails this table instead of passing silently.
INVALID_FIXTURE_EXPECTATIONS = {
    "method-intake-show-params--unknown-key": ("unevaluatedProperties", "profile_id"),
    "method-intake-show-result--missing-data": ("required", "'data' is a required property"),
    "method-plan-show-params--root-not-a-string": ("type", "$.root"),
    "method-plan-show-result--missing-issues": ("required", "'issues' is a required property"),
    "method-scope-show-params--root-empty-string": ("minLength", "$.root"),
    "method-scope-show-result--issue-location-wrong-type": ("type", "$.issues[0].location"),
    "method-session-initialize-params--missing-client-version": (
        "required",
        "'client_version' is a required property",
    ),
    "method-session-initialize-result--missing-methods": (
        "required",
        "'methods' is a required property",
    ),
    "method-workspace-show-params--missing-root": ("required", "'root' is a required property"),
    "method-workspace-show-result--ok-not-boolean": ("type", "$.ok"),
    "method-workspace-validate-params--root-wrong-type": ("type", "$.root"),
    "method-workspace-validate-result--issues-not-an-array": ("type", "$.issues"),
    "protocol-envelope-request--id-not-a-string": ("type", "$.id"),
    "protocol-envelope-request--missing-protocol": (
        "required",
        "'protocol' is a required property",
    ),
    "protocol-envelope-response--id-missing": ("required", "'id' is a required property"),
    "protocol-envelope-response--result-and-error-both-present": ("oneOf", "$"),
    "protocol-error--unknown-code": ("enum", "$.code"),
    "protocol-handshake-result--methods-entry-not-a-string": ("type", "$.methods[1]"),
    "protocol-service-result--issue-missing-code": ("required", "'code' is a required property"),
}


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------


def _schema_paths() -> list[Path]:
    if not SCHEMAS_DIR.is_dir():
        return []
    return sorted(SCHEMAS_DIR.glob(f"*{SCHEMA_FILE_SUFFIX}"))


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


SCHEMA_PATHS = _schema_paths()
SCHEMA_DOCS = {path.name[: -len(SCHEMA_FILE_SUFFIX)]: _load(path) for path in SCHEMA_PATHS}


def _fail_closed(uri: str):
    """The registry's `retrieve` callback. Every protocol schema is pre-loaded before any lookup, so
    reaching this means a `$ref` to something that does not exist -- which must fail immediately, not
    resolve over the network. Same fail-closed posture as `tools/assessment/resolver.py`."""
    raise AssertionError(
        f"{uri!r} is not a registered protocol schema -- the protocol registry is offline and "
        f"pre-loaded; nothing is fetched at resolve time"
    )


@pytest.fixture(scope="module")
def protocol_registry() -> Registry:
    """Every protocol schema keyed by its own `$id`, and nothing else. Kept entirely separate from
    `resolver.build_registry()`: mixing them is precisely what the separate `$id` namespace exists to
    make impossible."""
    registry: Registry = Registry(retrieve=_fail_closed)
    for doc in SCHEMA_DOCS.values():
        registry = registry.with_resource(
            doc["$id"], Resource.from_contents(doc, default_specification=DRAFT202012)
        )
    return registry


def _validator(stem: str, registry: Registry) -> Draft202012Validator:
    return Draft202012Validator(SCHEMA_DOCS[stem], registry=registry)


def _fixture_stems(directory: Path) -> list[str]:
    if not directory.is_dir():
        return []
    return sorted(path.stem for path in directory.glob("*.json"))


VALID_FIXTURE_STEMS = _fixture_stems(VALID_FIXTURES_DIR)
INVALID_FIXTURE_STEMS = _fixture_stems(INVALID_FIXTURES_DIR)


def _schema_stem_for_fixture(fixture_stem: str) -> str:
    """A fixture names its schema in its own filename: `<stem>.json` for a valid document,
    `<stem>--<reason>.json` for an invalid one. Mechanical on purpose -- a sidecar manifest could
    drift from the files it describes, and a fixture filed under a schema that does not exist fails
    loudly below rather than being skipped."""
    return fixture_stem.split("--", 1)[0]


# --------------------------------------------------------------------------
# The suite is only worth what it covers.
# --------------------------------------------------------------------------


def test_the_protocol_schema_directory_is_populated():
    """Non-vacuity for every parameterized test below: an empty glob would make them all pass by
    generating no cases at all."""
    assert len(SCHEMA_DOCS) == 17, sorted(SCHEMA_DOCS)
    assert len(VALID_FIXTURE_STEMS) == 17
    assert len(INVALID_FIXTURE_STEMS) == 19


def test_every_schema_has_at_least_one_valid_and_one_invalid_fixture():
    """So a schema added later cannot ship unexercised -- the failure mode a per-fixture-driven
    suite has by construction, since a schema with no fixtures generates no cases."""
    covered_valid = {_schema_stem_for_fixture(stem) for stem in VALID_FIXTURE_STEMS}
    covered_invalid = {_schema_stem_for_fixture(stem) for stem in INVALID_FIXTURE_STEMS}

    assert set(SCHEMA_DOCS) - covered_valid == set()
    assert set(SCHEMA_DOCS) - covered_invalid == set()
    # And the other direction: no fixture names a schema that does not exist.
    assert covered_valid - set(SCHEMA_DOCS) == set()
    assert covered_invalid - set(SCHEMA_DOCS) == set()


def test_every_invalid_fixture_declares_the_reason_it_is_expected_to_fail_for():
    assert set(INVALID_FIXTURE_STEMS) == set(INVALID_FIXTURE_EXPECTATIONS)


# --------------------------------------------------------------------------
# Conformance
# --------------------------------------------------------------------------


@pytest.mark.parametrize("fixture_stem", VALID_FIXTURE_STEMS)
def test_every_valid_fixture_validates_against_its_named_schema(fixture_stem, protocol_registry):
    schema_stem = _schema_stem_for_fixture(fixture_stem)
    document = _load(VALID_FIXTURES_DIR / f"{fixture_stem}.json")

    errors = sorted(
        _validator(schema_stem, protocol_registry).iter_errors(document),
        key=lambda err: err.json_path,
    )

    assert errors == [], [f"{err.json_path}: {err.message}" for err in errors]


def _error_signatures(errors) -> Iterator[tuple[str, str, str]]:
    """`(keyword, instance location, message)` for every error, including the ones nested inside a
    failed `oneOf`/`anyOf` branch -- otherwise a fixture whose intended failure is reported in a
    branch context would look like it failed for the wrong reason."""
    for error in errors:
        yield error.validator, error.json_path, error.message
        yield from _error_signatures(error.context)


@pytest.mark.parametrize("fixture_stem", INVALID_FIXTURE_STEMS)
def test_every_invalid_fixture_fails_for_its_intended_reason(fixture_stem, protocol_registry):
    schema_stem = _schema_stem_for_fixture(fixture_stem)
    document = _load(INVALID_FIXTURES_DIR / f"{fixture_stem}.json")
    expected_keyword, expected_token = INVALID_FIXTURE_EXPECTATIONS[fixture_stem]

    errors = list(_validator(schema_stem, protocol_registry).iter_errors(document))
    assert errors != [], f"{fixture_stem} was supposed to violate {schema_stem}, but validated"

    signatures = list(_error_signatures(errors))
    matched = [
        signature
        for signature in signatures
        if signature[0] == expected_keyword
        and (expected_token == signature[1] or expected_token in signature[2])
    ]

    assert matched != [], (
        f"{fixture_stem} failed, but not for the reason its name claims "
        f"({expected_keyword} / {expected_token!r}). Actual errors: {signatures!r}"
    )


# --------------------------------------------------------------------------
# Identity and namespace separation
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", SCHEMA_PATHS, ids=lambda path: path.name)
def test_every_schema_id_matches_its_own_filename_and_the_protocol_namespace(path: Path):
    """Exact equality against the filename, as on the assessment side: under a shape-only check
    `method-scope-show-params.schema.json` could carry any well-formed protocol `$id` and still pass,
    and the dispatcher's registry would then point a method at the wrong contract."""
    declared = _load(path)["$id"]
    expected = f"{PROTOCOL_ID_PREFIX}{path.name[: -len(SCHEMA_FILE_SUFFIX)]}:v1"

    assert PROTOCOL_ID_PATTERN.match(declared), declared
    assert declared == expected
    assert not declared.startswith(ASSESSMENT_ID_PREFIX)


def test_no_two_protocol_schemas_share_an_id():
    ids = [doc["$id"] for doc in SCHEMA_DOCS.values()]
    assert len(set(ids)) == len(ids), sorted(ids)


def test_no_protocol_schema_reaches_the_assessment_offline_registry():
    """The separation that keeps a transport contract out of the assessment-document registry -- and
    out of reach of the no-`enum` rule that governs it. `build_registry()` loads
    `tools/assessment/schemas/*.json` plus `catalog/vocabulary.yaml`; a protocol schema appearing
    there would mean someone had moved or copied a file into the assessment schema directory."""
    registered = set(iter(resolver.build_registry()))

    assert [uri for uri in registered if uri.startswith(PROTOCOL_ID_PREFIX)] == []
    for doc in SCHEMA_DOCS.values():
        assert doc["$id"] not in registered
        with pytest.raises(resolver.UnresolvableReferenceError):
            resolver.resolve_ref(resolver.build_registry(), doc["$id"])


@pytest.mark.parametrize("path", SCHEMA_PATHS, ids=lambda path: path.name)
def test_no_protocol_schema_retains_the_old_project_name_or_a_rejected_scheme(path: Path):
    """The same identity scan the assessment schemas get (`test_schema_conventions.py`), applied to
    the namespace that would otherwise escape it entirely -- these files are matched by no glob
    there."""
    text = path.read_text(encoding="utf-8").lower()

    assert "a3se" not in text
    assert "urn:xavet:" not in text


# --------------------------------------------------------------------------
# Schema conventions
# --------------------------------------------------------------------------


def _walk(node: Any, pointer: str = "") -> Iterator[tuple[str, dict]]:
    """Every dict inside `node`, with its JSON pointer."""
    if isinstance(node, dict):
        yield pointer, node
        for key, value in node.items():
            yield from _walk(value, f"{pointer}/{key.replace('~', '~0').replace('/', '~1')}")
    elif isinstance(node, list):
        for index, item in enumerate(node):
            yield from _walk(item, f"{pointer}/{index}")


@pytest.mark.parametrize("stem", sorted(SCHEMA_DOCS))
def test_every_object_subschema_is_closed_unless_deliberately_open(stem):
    """Closedness policy, matching the assessment side's: an object subschema that does not say
    `unevaluatedProperties: false` silently accepts anything a client invents. The two documented
    exceptions are the envelope's `params` and `result` passthroughs -- see
    `OPEN_OBJECT_SUBSCHEMAS`."""
    offending = [
        pointer
        for pointer, node in _walk(SCHEMA_DOCS[stem])
        if node.get("type") == "object"
        and node.get("unevaluatedProperties") is not False
        and (stem, pointer) not in OPEN_OBJECT_SUBSCHEMAS
    ]

    assert offending == [], f"{stem} has open object subschema(s): {offending!r}"


@pytest.mark.parametrize("stem", sorted(SCHEMA_DOCS))
def test_every_schema_root_is_an_object_shape_or_a_named_alias(stem):
    """A protocol schema is either a shape (`type: object`) or an alias for one (`$ref` with a
    title/description of its own). The per-method result documents are aliases on purpose: they
    exist as separate files so a single method's contract can be tightened later without touching
    any other method's, which is extensibility rule 6 read forwards."""
    doc = SCHEMA_DOCS[stem]

    assert doc.get("title"), stem
    assert doc.get("description"), stem
    assert doc.get("type") == "object" or "$ref" in doc, stem


@pytest.mark.parametrize("stem", sorted(SCHEMA_DOCS))
def test_every_ref_resolves_through_the_protocol_registry(stem, protocol_registry):
    """A `$ref` that merely *looks* absolute still dangles: `jsonschema` dereferences one only when
    validation actually reaches it, so a typo under a property no fixture populates would never be
    caught by the conformance cases above."""
    doc = SCHEMA_DOCS[stem]
    base = doc["$id"]
    resolver_ = protocol_registry.resolver(base_uri=base)

    for pointer, node in _walk(doc):
        ref = node.get("$ref")
        if ref is None:
            continue
        assert ref.startswith((PROTOCOL_ID_PREFIX, "#")), (stem, pointer, ref)
        resolver_.lookup(ref)


# --------------------------------------------------------------------------
# Extensibility rules 1, 2, 3 and 6
# --------------------------------------------------------------------------


def _constraint_values(doc: Any) -> list[Any]:
    """Every value any `enum`, `const` or `pattern` in `doc` constrains against -- i.e. everything
    the schema actually matches instances on, as opposed to prose it merely mentions."""
    values: list[Any] = []
    for _pointer, node in _walk(doc):
        if "const" in node:
            values.append(node["const"])
        if "pattern" in node:
            values.append(node["pattern"])
        values.extend(node.get("enum", []))
    return values


def test_rule_1_the_request_envelope_never_constrains_which_methods_exist():
    """Extensibility rule 1, the load-bearing one. The envelope validates `protocol`, `id`, `method`
    and `params` as shapes and stops: no `enum` over `method`, no `pattern` (a lexical pattern is a
    second place to edit when a method with an unforeseen shape arrives), and no in-place applicator
    selecting a per-method schema. Checked structurally rather than textually, so the documents stay
    free to *describe* the method surface in prose."""
    envelope = SCHEMA_DOCS["protocol-envelope-request"]
    method_subschema = envelope["properties"]["method"]

    assert method_subschema == {
        "type": "string",
        "minLength": 1,
        "description": method_subschema["description"],
    }

    for pointer, node in _walk(envelope):
        for applicator in ("oneOf", "anyOf", "allOf", "if", "then", "else", "$ref", "enum"):
            assert applicator not in node, (pointer, applicator)

    # The only value the request envelope matches an instance against is the contract version.
    assert _constraint_values(envelope) == [PROTOCOL_VERSION_TOKEN]


def test_rule_1_no_envelope_or_shared_schema_names_a_method():
    """The other half of rule 1: nothing outside the per-method documents may match on a method name.
    `protocol-*` schemas are the shared ones; a method name appearing in any `enum`/`const`/`pattern`
    of one would be an envelope-level method registry by another name."""
    shared = {stem: doc for stem, doc in SCHEMA_DOCS.items() if stem.startswith("protocol-")}
    assert len(shared) == 5, sorted(shared)

    for stem, doc in shared.items():
        constrained = [str(value) for value in _constraint_values(doc)]
        for method in V1_METHOD_SURFACE + FUTURE_METHODS:
            assert not any(method in value for value in constrained), (stem, method)


def test_rule_2_every_method_has_its_own_params_and_result_schema():
    """Rule 2: one params document and one result document per method, selected by the dispatcher's
    registry after reading `method` -- never reached from an envelope. The naming is mechanical
    (dots hyphenate) so a method cannot be silently filed under a schema that does not exist."""
    for method in V1_METHOD_SURFACE:
        stem = f"method-{method.replace('.', '-')}"
        assert f"{stem}-params" in SCHEMA_DOCS, method
        assert f"{stem}-result" in SCHEMA_DOCS, method

    # Exactly the six v1.0 methods have method schemas: no orphan, no method missing one.
    method_stems = {stem for stem in SCHEMA_DOCS if stem.startswith("method-")}
    expected = {
        f"method-{method.replace('.', '-')}-{kind}"
        for method in V1_METHOD_SURFACE
        for kind in ("params", "result")
    }
    assert method_stems == expected

    # And no shared schema points *into* a per-method one -- the direction of reference matters:
    # a method schema may reuse a shared shape, never the reverse.
    method_ids = {SCHEMA_DOCS[stem]["$id"] for stem in method_stems}
    for stem, doc in SCHEMA_DOCS.items():
        if stem.startswith("method-"):
            continue
        for _pointer, node in _walk(doc):
            assert node.get("$ref") not in method_ids, (stem, node.get("$ref"))


def test_rule_3_the_capability_list_is_constrained_by_element_shape_never_membership():
    handshake = SCHEMA_DOCS["protocol-handshake-result"]
    methods = handshake["properties"]["methods"]

    assert methods["type"] == "array"
    assert methods["items"]["type"] == "string"
    for membership_keyword in (
        "enum",
        "const",
        "contains",
        "minContains",
        "maxContains",
        "prefixItems",
        "minItems",
        "maxItems",
    ):
        assert membership_keyword not in methods, membership_keyword
    assert _constraint_values(handshake) == []


def test_rule_6_a_hypothetical_sixth_method_needs_no_edit_to_any_existing_schema(
    protocol_registry,
):
    """Rules 1, 2, 3 and 6 proven now rather than discovered broken in M2Dc.

    A request for a method that does not exist yet, carrying params no committed schema describes,
    still validates against the **committed** request envelope; a handshake result advertising all
    seven future methods still validates against the **committed** handshake schema. Nothing here
    edits a file, and the assertions above establish that nothing *could* have needed editing: no
    committed shared schema matches on a method name.
    """
    request_envelope = _validator("protocol-envelope-request", protocol_registry)
    handshake = _validator("protocol-handshake-result", protocol_registry)

    for method in FUTURE_METHODS:
        request_envelope.validate(
            {
                "protocol": PROTOCOL_VERSION_TOKEN,
                "id": "42",
                "method": method,
                "params": {
                    "root": "/srv/assessments/ws-0001",
                    "actor": "an assessor",
                    "confirmed": True,
                },
            }
        )

    handshake.validate(
        {
            "server_version": "0.2.0",
            "protocol_version": "1.1",
            "methods": [*V1_METHOD_SURFACE, *FUTURE_METHODS],
        }
    )

    # An old client's handshake -- today's five capabilities -- is still valid too, so the list is
    # extensible in both directions rather than merely growing.
    handshake.validate(
        {"server_version": "0.1.0", "protocol_version": "1.0", "methods": list(V1_METHOD_SURFACE)}
    )


def test_the_sixth_method_proof_is_not_vacuous(protocol_registry):
    """If the envelope schema ever stopped constraining anything, the proof above would pass by
    accepting everything. It must still reject a frame that is genuinely malformed."""
    request_envelope = _validator("protocol-envelope-request", protocol_registry)

    assert not request_envelope.is_valid(
        {"protocol": "xavet/2", "id": "42", "method": "plan.freeze"}
    )
    assert not request_envelope.is_valid({"protocol": PROTOCOL_VERSION_TOKEN, "id": "42"})
    assert not request_envelope.is_valid(
        {"protocol": PROTOCOL_VERSION_TOKEN, "id": "42", "method": "plan.freeze", "extra": 1}
    )


# --------------------------------------------------------------------------
# Declaration: the delta sets and the distribution
# --------------------------------------------------------------------------


def test_the_protocol_schemas_on_disk_are_exactly_the_declared_ones():
    """ "Staged expectations, not deferred ones": a schema can only appear here by being declared in
    `EXPECTED_PROTOCOL_SCHEMAS` in the same commit, and a declaration with no file behind it is
    equally a failure."""
    on_disk = {path.name for path in SCHEMA_PATHS}

    assert on_disk == _wheel_inventory.EXPECTED_PROTOCOL_SCHEMAS


def test_the_protocol_fixtures_on_disk_are_exactly_the_declared_ones():
    on_disk = {
        str(path.relative_to(PROTOCOL_DIR)).replace("\\", "/")
        for path in FIXTURES_DIR.rglob("*")
        if path.is_file()
    }

    assert on_disk == _wheel_inventory.EXPECTED_PROTOCOL_FIXTURES


def test_the_protocol_package_marker_is_declared_and_holds_no_code():
    """The marker belongs in `EXPECTED_PROTOCOL_PACKAGE_MARKERS`, never in
    `EXPECTED_PROTOCOL_MODULES` -- the two guards they feed disagree about `__init__.py` on
    purpose."""
    marker = "tools/assessment/workbench/protocol/__init__.py"

    assert _wheel_inventory.EXPECTED_PROTOCOL_PACKAGE_MARKERS == {marker}
    assert marker not in _wheel_inventory.EXPECTED_PROTOCOL_MODULES
    assert (REPO_ROOT / marker).is_file()


def test_the_protocol_package_is_registered_for_distribution():
    """`pyproject.toml` uses an explicit `packages` list and explicit `package-data` globs, so an
    unregistered package is silently absent from the wheel however many modules it holds, and an
    unlisted data glob silently drops every schema the server reads at runtime. Registered in this
    task rather than later: `REQUIRED_MODULES` starts growing in task 3, and the wheel-contents test
    fails for any module whose package is unregistered."""
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")

    assert '"tools.assessment.workbench.protocol"' in pyproject
    assert '"tools.assessment.workbench.protocol" = ["schemas/*.json", "fixtures/**"]' in pyproject


def test_the_protocol_contract_document_carries_the_frozen_status():
    """Task 13 flipped this claim, and only there: nothing was allowed to say `v1 frozen` before an
    independent TypeScript client had driven a real Python server process end to end. Asserted here
    as well as in `test_m2db1_acceptance.py` because this module is where every *other* claim about
    the committed schemas is made, and a document whose status disagreed with them would be the one
    inconsistency none of the schema assertions could see."""
    document = (REPO_ROOT / "docs" / "assessor-workbench-protocol.md").read_text(encoding="utf-8")

    assert "**Status: v1 frozen.**" in document
    assert "**Status: v1 candidate.**" not in document
