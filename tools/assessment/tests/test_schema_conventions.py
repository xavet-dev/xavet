"""Schema-conventions meta-test (Task 13).

Per the plan's Testing Strategy section, this walks every `schemas/*.json` file present under
`tools/assessment/schemas/` and asserts the conventions below hold for **all** of them,
generically -- by globbing the directory rather than naming any specific schema file, so this module
keeps passing unmodified once Part B adds `reference-project-contract.schema.json` and
`reference-fact-manifest.schema.json` to the same directory, with no changes needed here:

1. No `enum` keyword appears anywhere in a `schemas/*.json` document. `vocabulary.yaml` (under
   `catalog/`, not `schemas/`, so never matched by this glob in the first place) is the single
   normative source for every enumeration; schemas only ever `$ref` into it
   (`tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1#/$defs/...`), never restate an `enum`
   inline.
2. Every subschema with `"type": "object"` **that names properties** sets
   `"unevaluatedProperties": false` as a sibling key -- the plan's schema-closedness policy
   (compatible with `if`/`then` composition, which is why the *partial* `if`/`then` branch
   subschemas, which never carry their own `"type": "object"`, are not themselves required to repeat
   it). A **map keyed by data** -- no `properties`, no `patternProperties`, and an
   `additionalProperties` *schema* every member is therefore checked against -- is exempt, and the
   exemption is a correction rather than a loosening: the keyword can reject nothing there, because
   `additionalProperties` already evaluates every member, and it *can* fire as annotation-dropping
   cascade noise when a member fails, reporting a perfectly legitimate key as "unexpected". Since
   `schema.py` joins every issue into one message, that noise reaches the operator at the head of
   the sentence, saying the opposite of the truth. A keyword that cannot add a rejection and can add
   a false one is worse than absent. (Older schemas that carry it on such a map are left alone: it
   is inert there, and rewriting a frozen schema to remove an inert keyword would be a contract
   change made for tidiness.)
3. Every `$ref` resolves to an absolute `tag:tarandevich.org,2026:xavet:...` URI. A same-document
   fragment ref (e.g. `"#/$defs/non_empty_string"`) satisfies this too: per RFC 3986 section 5.3
   same-document reference resolution, a fragment-only reference resolves against the enclosing
   document's own `$id` (always an absolute RFC 4151 `tag:` URI here), so it *becomes* an absolute
   `tag:tarandevich.org,2026:xavet:...` reference once resolved -- it is never a relative file path
   or an external network URL. This is exactly the registry's own fail-closed, packaging-safe design
   in `resolver.py` ("Absolute `$id`s/`$ref`s -- there is no relative-path or filename-based
   resolution").
4. Every `$ref` additionally *resolves* -- the target really exists. Point 3 only checks the
   reference's shape, which a typo preserves (`...:assessment:vocabularry:v1#/$defs/gate_id` and
   `#/$defs/non_empty_strng` both still look absolute), so each `$ref` is put through the package's
   own offline registry as well. Nothing else in the suite covers this: `jsonschema` resolves a
   `$ref` only when validation actually reaches it, so a dangling reference under a property no
   fixture populates is never dereferenced and never fails.
5. Every schema's own `$id` is versioned, lexically well-formed
   (`tag:tarandevich.org,2026:xavet:assessment:<name>:v<digits>`) and carries the schema's **own
   filename** as its `<name>` -- exact equality, not merely a matching shape -- with no two owned
   identifiers colliding. This is the assessment-side counterpart of the same exact-equality pin on
   the EPB side (`tools/harness/tests/test_schema.py`).
6. No owned identity document -- the `schemas/*.json` files *plus* `catalog/vocabulary.yaml`, which
   carries the 17th `$id` -- contains the old project name in any form, and none uses the
   `urn:xavet:` scheme the rename plan's decision D4 explicitly rejected (`xavet` is not an
   IANA-registered URN namespace under RFC 8141, so `urn:xavet:` would carry the old defect forward
   under a new name).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools.assessment import resolver

SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"
VOCABULARY_PATH = Path(__file__).resolve().parent.parent / "catalog" / "vocabulary.yaml"

#: Every schema file is `<name>.schema.json`, and `<name>` is the `$id`'s name component verbatim
#: (decision D4: `tag:tarandevich.org,2026:xavet:assessment:<schema-name>:v1`). Note the naming
#: convention differs from the EPB side on purpose: assessment schema files hyphenate
#: (`sut-profile.schema.json`), EPB ones use underscores (`behavior_semantics.schema.json`). Neither
#: side transforms the stem -- both pin the `$id` to the filename exactly as written.
SCHEMA_FILE_SUFFIX = ".schema.json"

#: Every identifier this project mints lives under this RFC 4151 `tag:` prefix (decision D4). Note
#: that a `tag:` URI contains both a comma and colons, so it is matched literally, never parsed --
#: the pattern below is built from the prefix rather than restating it, so the literal is written
#: exactly once in this module.
PROJECT_ID_PREFIX = "tag:tarandevich.org,2026:xavet:"
ASSESSMENT_ID_PREFIX = f"{PROJECT_ID_PREFIX}assessment:"
SCHEMA_ID_PATTERN = re.compile(rf"^{re.escape(ASSESSMENT_ID_PREFIX)}[a-z0-9-]+:v\d+$")

#: Lowercase fragments that must never reappear in an owned identity document, matched
#: case-insensitively against the raw file text:
#:
#: * `a3se` -- the old project name in *any* position and any casing. Deliberately the bare name
#:   rather than the two retired schemes (`urn:a3se:`, `a3se.dev`): those are strictly narrower, and
#:   the class of residue that actually slipped through the rename was a human-readable `title`
#:   ("a3se Finding"), which neither scheme-shaped fragment would have caught.
#: * `urn:xavet:` -- the scheme D4 rejected. It has never existed in this tree; it is forbidden
#:   pre-emptively because the obvious wrong way to redo this rename is a naive `a3se` -> `xavet`
#:   substitution that would mint exactly this.
FORBIDDEN_ID_FRAGMENTS = ("a3se", "urn:xavet:")


def _schema_paths() -> list[Path]:
    """Every `schemas/*.json` file present, sorted for deterministic test output. Generic by
    construction -- adding a new schema file under `schemas/` is automatically covered, no edit
    needed here."""
    if not SCHEMAS_DIR.is_dir():
        return []
    return sorted(SCHEMAS_DIR.glob("*.json"))


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _iter_dicts(node: Any):
    """Yield every dict found anywhere within `node`, recursively (including `node` itself if it is
    a dict). Schema documents here are pure nested dict/list/scalar structures, so this single
    generic walk is enough to visit every subschema, `properties` map, `$defs` entry, etc."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_dicts(item)


def _resolve_ref(base_id: str, ref: str) -> str:
    """Resolve a `$ref` string against its enclosing document's `$id` (`base_id`). Only the
    same-document fragment-only case (`ref` starting with `"#"`) needs real resolution here -- every
    `$ref` in this package's schemas is either that or already an absolute
    `tag:tarandevich.org,2026:xavet:...` URI (see module docstring, point 3); anything else (a
    relative path, an external URL, ...) is returned unresolved and will correctly fail the
    `PROJECT_ID_PREFIX` assertion."""
    if ref.startswith("#"):
        return base_id.split("#", 1)[0] + ref
    return ref


SCHEMA_FILES = _schema_paths()
SCHEMA_DOCS = {path.name: _load(path) for path in SCHEMA_FILES}

#: Every document whose raw text this package owns as an *identity* surface. `vocabulary.yaml` is
#: the 17th: it lives under `catalog/`, so the `schemas/*.json` glob above never reaches it, yet it
#: carries its own `$id`, `title` and `description` and is exactly as much a part of the project's
#: minted identity as the schemas that `$ref` into it.
IDENTITY_DOCUMENT_PATHS = [*SCHEMA_FILES, VOCABULARY_PATH]


def _expected_id(path: Path) -> str:
    """The one `$id` a schema file is allowed to carry, derived from its own filename."""
    return f"{ASSESSMENT_ID_PREFIX}{path.name[: -len(SCHEMA_FILE_SUFFIX)]}:v1"


@pytest.fixture(scope="module")
def registry():
    """The package's own offline, fail-closed registry: every `schemas/*.json` document plus
    `catalog/vocabulary.yaml`, each keyed by its own `$id`, with no network access and no filesystem
    fallback. Reused rather than reimplemented here on purpose -- the question these conventions ask
    is whether a `$ref` resolves *in production*, and this is the resolver production uses."""
    return resolver.build_registry()


def test_at_least_the_seven_part_a_schemas_are_present():
    # Sanity check that this meta-test is actually exercising real files, not silently vacuous.
    assert len(SCHEMA_FILES) >= 7


@pytest.mark.parametrize("name", sorted(SCHEMA_DOCS))
def test_no_enum_keyword_outside_vocabulary(name):
    doc = SCHEMA_DOCS[name]
    offending = [node for node in _iter_dicts(doc) if "enum" in node]
    assert offending == [], (
        f"{name} declares 'enum' locally: {offending!r} -- enums must live only in "
        f"catalog/vocabulary.yaml, referenced via an absolute {ASSESSMENT_ID_PREFIX}... $ref"
    )


def _is_data_keyed_map(node: dict) -> bool:
    """Whether `node` is an object whose members are keys of data rather than named fields.

    Exactly the shape convention 2 exempts: nothing named, and an `additionalProperties` *schema*
    that therefore evaluates every member there can be. `additionalProperties: false` is not that
    shape -- it names no member schema and closes the object, which is a different statement.
    """
    return (
        isinstance(node.get("additionalProperties"), dict)
        and "properties" not in node
        and "patternProperties" not in node
    )


@pytest.mark.parametrize("name", sorted(SCHEMA_DOCS))
def test_every_object_schema_naming_properties_sets_unevaluated_properties_false(name):
    doc = SCHEMA_DOCS[name]
    offending = [
        node
        for node in _iter_dicts(doc)
        if node.get("type") == "object"
        and node.get("unevaluatedProperties") is not False
        and not _is_data_keyed_map(node)
    ]
    assert offending == [], (
        f"{name} has an object subschema without unevaluatedProperties: false: {offending!r}"
    )


def test_the_data_keyed_map_exemption_is_narrow():
    """Non-vacuity for the exemption above: it must not become a way to leave an object open.

    An object with named properties is not exempt however it constrains the rest of them, and
    `additionalProperties: false` is not the exempt shape either -- only a map whose every member is
    checked against one member schema, where the keyword it exempts could reject nothing at all.
    """
    assert _is_data_keyed_map({"type": "object", "additionalProperties": {"type": "string"}})
    assert not _is_data_keyed_map(
        {"type": "object", "properties": {"a": {}}, "additionalProperties": {"type": "string"}}
    )
    assert not _is_data_keyed_map({"type": "object", "additionalProperties": False})
    assert not _is_data_keyed_map({"type": "object", "properties": {"a": {}}})
    assert not _is_data_keyed_map(
        {"type": "object", "patternProperties": {"^a": {}}, "additionalProperties": {}}
    )
    # And the guard itself still rejects a real open object, exemption or not.
    assert [
        node
        for node in _iter_dicts({"type": "object", "properties": {"a": {"type": "string"}}})
        if node.get("type") == "object"
        and node.get("unevaluatedProperties") is not False
        and not _is_data_keyed_map(node)
    ]


@pytest.mark.parametrize("name", sorted(SCHEMA_DOCS))
def test_every_ref_resolves_to_an_absolute_tag_uri(name):
    doc = SCHEMA_DOCS[name]
    base_id = doc["$id"]
    offending = []
    for node in _iter_dicts(doc):
        ref = node.get("$ref")
        if ref is None:
            continue
        resolved = _resolve_ref(base_id, ref)
        if not resolved.startswith(PROJECT_ID_PREFIX):
            offending.append(ref)
    assert offending == [], (
        f"{name} has $ref(s) that do not resolve to an absolute {PROJECT_ID_PREFIX}... "
        f"reference: {offending!r}"
    )


@pytest.mark.parametrize("name", sorted(SCHEMA_DOCS))
def test_every_ref_resolves_through_the_offline_registry(name, registry):
    """The other half of convention 3 (docstring point 4): the target must exist, not merely be
    spelled like an absolute `tag:` URI. A single mistyped character keeps the shape intact
    (`...:assessment:vocabularry:v1`, `#/$defs/non_empty_strng`), so the assertion above passes and
    the reference still dangles. Resolved through `resolver.build_registry()` -- the same
    fail-closed registry `schema.py` validates with -- so this covers both halves of a reference:
    an unregistered base URI and a JSON pointer that does not exist inside a registered document.
    """
    doc = SCHEMA_DOCS[name]
    base_id = doc["$id"]
    offending = {}
    for node in _iter_dicts(doc):
        ref = node.get("$ref")
        if ref is None:
            continue
        try:
            resolver.resolve_ref(registry, _resolve_ref(base_id, ref))
        except resolver.UnresolvableReferenceError as exc:
            offending[ref] = str(exc)
    assert offending == {}, (
        f"{name} has dangling $ref(s) -- absolute-looking but resolving to nothing in the offline "
        f"registry: {offending!r}"
    )


def test_every_schema_id_matches_its_own_filename_and_is_versioned(registry):
    """Docstring point 5. Exact equality against the filename, not just a matching shape: under a
    shape-only check `sut-profile.schema.json` could carry
    `tag:tarandevich.org,2026:xavet:assessment:participant:v1` (or any other well-formed name) and
    still pass. This mirrors the EPB side's `loaded["$id"] == f"{EPB_SCHEMA_ID_PREFIX}{name}:v1"`.

    The `:v1` literal is deliberate and shared with that counterpart: every owned schema is at v1,
    and a version bump is a deliberate migration that *should* have to update this pin rather than
    slip through a `v\\d+` wildcard.
    """
    unexpected_names = [
        path.name for path in SCHEMA_FILES if not path.name.endswith(SCHEMA_FILE_SUFFIX)
    ]
    assert unexpected_names == [], (
        f"schema file(s) not named <name>{SCHEMA_FILE_SUFFIX}, so no $id can be derived from the "
        f"filename: {unexpected_names!r}"
    )

    ids = [doc["$id"] for doc in SCHEMA_DOCS.values()]
    malformed = [schema_id for schema_id in ids if not SCHEMA_ID_PATTERN.match(schema_id)]
    assert malformed == [], (
        f"$id(s) not of the form {ASSESSMENT_ID_PREFIX}<name>:v<digits>: {malformed!r}"
    )

    mismatched = {
        path.name: {"declared": SCHEMA_DOCS[path.name]["$id"], "expected": _expected_id(path)}
        for path in SCHEMA_FILES
        if SCHEMA_DOCS[path.name]["$id"] != _expected_id(path)
    }
    assert mismatched == {}, (
        f"schema $id(s) disagree with their own filename: {mismatched!r} -- decision D4 pins the "
        f"identifier to {ASSESSMENT_ID_PREFIX}<schema-name>:v1 where <schema-name> is the file stem"
    )

    # Collision check, kept even though the equality above already forces distinct `$id`s across
    # distinct filenames: the filenames are not the whole identifier space. `catalog/vocabulary.yaml`
    # mints `...:assessment:vocabulary:v1` from outside `schemas/`, so a file named
    # `vocabulary.schema.json` would satisfy every assertion above and silently overwrite the
    # vocabulary in the registry. Counted through the registry because that is where the collision
    # would actually materialize -- as a lost entry.
    registered_ids = set(iter(registry))
    assert len(registered_ids) == len(SCHEMA_DOCS) + 1, (
        f"the registry holds {len(registered_ids)} identifier(s) but {len(SCHEMA_DOCS)} schema(s) "
        f"plus vocabulary.yaml were registered -- two owned documents share an $id: "
        f"{sorted(registered_ids)!r}"
    )


@pytest.mark.parametrize("path", IDENTITY_DOCUMENT_PATHS, ids=lambda path: path.name)
def test_no_owned_identity_document_retains_the_old_name_or_a_rejected_scheme(path: Path):
    """Negative counterpart to the `$id`/`$ref` assertions above: scan the raw file text so a stale
    name is caught wherever it hides -- `$id`, `$ref`, `$comment`, `title`, `description`, an
    example value, even a leading file comment -- not only in the keys the structural walks visit.
    The structural assertions only ever look at `$id`/`$ref`; the residue this catches does not
    live there."""
    text = path.read_text(encoding="utf-8").lower()
    offending = [fragment for fragment in FORBIDDEN_ID_FRAGMENTS if fragment in text]
    assert offending == [], (
        f"{path.name} still contains the retired project name or a rejected identifier scheme "
        f"{offending!r} -- the rename is a hard cutover (decision D1) and every owned identifier "
        f"must use {PROJECT_ID_PREFIX}... (RFC 4151 tag: URI, decision D4); urn:xavet: is rejected "
        f"because xavet is not an IANA-registered URN namespace"
    )
