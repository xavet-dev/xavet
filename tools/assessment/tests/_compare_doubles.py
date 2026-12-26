"""The scaffolding the comparison suites share, parameterized by content.

`test_cli_arxml_compare*.py` and `test_compare_oracle_seeded.py` both need a *whole* reference to
point a comparison at -- an architecture document, a fact manifest, an `architecture-join.yaml` and
a reference project contract whose `fact_manifest_ref.content_hash` is the manifest's actual bytes
-- and both need a per-test policy beside it. They needed different content and grew two copies of
the same hundred-odd lines of scaffolding, byte-identical in places, which is the shape this tree
already has a name for: `_wheel_inventory.py`, `_arxml_doubles.py` and `_vocabulary_snapshot.py` are
all shared test helpers for exactly this reason.

**What is shared here is the scaffolding, never the content.** Every reference-specific value -- the
reference id, the documents, the facts, the collection map, the source tags -- is an argument. That
is not incidental tidiness: the committed reference is EPB, these two are *fixtures*, and a helper
that knew what a reference looks like would be a third reference nobody committed.

The contract's `content_hash` is computed from the manifest bytes this module just wrote, rather than
passed in, because `compare` refuses a manifest whose bytes are not the ones the contract was
authored against -- so a fixture that let the two drift would be exercising that refusal instead of
whatever it was written for.

**The in-memory half was consolidated later, on the same argument.** Tasks 4 and 5 each wrote a
`_records`, an `_identity_map`, an `_expected_projection` and a byte-identical `EMPTY_COLLECTIONS`
for their own suite, and Tasks 5 and 6 wrote two `_duplicate_group`s whose *signatures were
incompatible* -- `(key, collection, record)` in one and `(key=None, collections=..., occurrences=2)`
in the other -- so a reader moving between two sibling suites had to re-learn the fixture. They are
one spelling here, parameterized exactly where the suites genuinely differ: which entities the world
holds, which identifier space it is written in, and whether a duplicate group carries the `path` and
`location` a real reader stamps on every occurrence.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import yaml

from tools.assessment.compare import expected as expected_module
from tools.assessment.compare import identity as identity_module

#: A YAML document nested far past the interpreter's recursion limit, shared by every suite that
#: drives one of this package's readers with untrusted content.
#:
#: `yaml.safe_load` burns several Python frames per nesting level and raises `RecursionError` --
#: a `RuntimeError`, **not** a `yaml.YAMLError` -- past roughly 494 levels on this interpreter, so a
#: reader catching only `YAMLError` lets it escape as an unhandled exception: exit 3 and a
#: traceback, which `docs/assessor-workbench-cli.md` reserves for a programming bug. A malformed
#: input file is an exit-1 refusal. This is the same case `workspace.load_workspace`,
#: `intake_commands` and `storage` already catch by name.
#:
#: 40 kB, which is the other half of the point: it is far inside the cap
#: `loading.read_bounded_bytes` enforces, so the byte cap is no defence against it.
NESTED_PAST_THE_RECURSION_LIMIT = "[" * 20_000 + "]" * 20_000


def _alias_fan_out_bomb(levels: int) -> str:
    """A YAML document of `levels` anchored sequences, each naming the previous one nine times."""
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    for level in range(1, levels):
        references = ", ".join([f"*a{level - 1}"] * 9)
        lines.append(f"a{level}: &a{level} [{references}]")
    return "\n".join(lines) + "\n"


#: A YAML **alias** bomb, the second way a tiny document becomes an unbounded walk -- and the one
#: neither :data:`NESTED_PAST_THE_RECURSION_LIMIT` nor `loading.read_bounded_bytes` touches.
#:
#: PyYAML *shares* an aliased node instead of copying it, so this parses in microseconds into a
#: small object graph -- a **DAG**. Everything downstream walks it as a **tree**:
#: `assessment_schema.validate_data`'s `iter_errors` descends into each of the nine references
#: separately, so the work is 9**levels while the text grows one ~46-byte line per level. Measured
#: through `identity.read_identity_map` before `reading._AliasFreeLoader` existed: 0.03 s at five
#: levels, 0.06 s at six, 0.40 s at seven, 4.08 s at eight -- ten times per added line, out of 540
#: bytes, with the 8 MiB cap leaving room for as many lines as anyone likes.
#:
#: Twelve levels, which is ~10**4 times the eight-level measurement above: a test that hangs for
#: hours on a regression is a test nobody keeps, and one that takes 0.000 s to refuse is a test that
#: cannot pass by accident either -- there is no threshold to tune, because the loader refuses the
#: alias itself rather than counting what it expands to.
ALIAS_FAN_OUT_BOMB = _alias_fan_out_bomb(12)


#: The small world every in-memory comparison suite is written against, as real-shaped
#: `canonical_id`s. Real EPB ones rather than invented, for the reason Task 1's suite uses them: an
#: invented id would let a narrowing of the grammar pass unnoticed. Shared because all three suites
#: had spelled the same strings, and a fourth spelling is free to differ by one character.
COMPONENT = "architecture:arxml-graph-entity:component/authored/EpbCtrl"
PORT = "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbSwitchPos"
OTHER_PORT = "architecture:arxml-graph-entity:port/authored/EpbCtrl/EpbActrDiagRaw"
INTERFACE = "architecture:arxml-graph-entity:interface/authored/EpbSwitchPosIf"
OTHER_INTERFACE = "architecture:arxml-graph-entity:interface/authored/EpbActrDiagRawIf"
DATA_TYPE = "architecture:arxml-graph-entity:data-type/authored/EpbSwitchPosSt"
COMPU_METHOD = "architecture:arxml-graph-entity:compu-method/authored/EpbSwitchPosSt"
CONNECTOR = "architecture:arxml-graph-entity:connector/authored/EpbSwitchPosConn"
RUNNABLE = "architecture:arxml-graph-entity:runnable/authored/EpbMain"
EVENT = "architecture:arxml-graph-entity:timing-event/authored/EpbMainTimer"

#: Which collection each of those belongs in. A superset: a suite whose world holds nine of the ten
#: looks up nine of these, and the entity is written into whichever collection this names, so "the
#: keys and the collections agree" stays true by construction rather than by two hand-kept tables.
COLLECTION_OF = {
    COMPONENT: "components",
    PORT: "ports",
    OTHER_PORT: "ports",
    INTERFACE: "interfaces",
    OTHER_INTERFACE: "interfaces",
    DATA_TYPE: "data_types",
    COMPU_METHOD: "compu_methods",
    CONNECTOR: "connectors",
    RUNNABLE: "runnables",
    EVENT: "events",
}

#: Every modelled collection a candidate projection carries, in the graph schema's order -- the
#: empty skeleton a fixture fills in. Written out rather than derived from
#: `arxml.entities.MODELLED_COLLECTIONS`, because a fixture derived from the production list would
#: agree with it about a collection the production list had dropped.
EMPTY_COLLECTIONS = (
    "components",
    "ports",
    "interfaces",
    "data_types",
    "compu_methods",
    "connectors",
    "runnables",
    "events",
)


def graph_records(
    keys: Mapping[str, str],
    *,
    unit_key: Optional[str] = None,
    enum_literals: Sequence[str] = ("Released", "Applied", "Error"),
) -> dict:
    """One internally consistent model, written in whichever key space `keys` names.

    The model is written **once** and parameterized by the identifier space, so that "one model in
    two identifier spaces" is a property of the fixture rather than a coincidence two suites
    maintain by hand -- which is the whole point of the translation `diff.py` performs.

    A record is emitted for each `canonical_id` `keys` carries, and for no others: a world without
    :data:`OTHER_INTERFACE` is a legitimate smaller world, and in it the second port points at the
    one interface there is. `unit_key` is the `UNIT-REF` target -- `None` for a world with no
    unmodelled entities, and a key in `unknown_entities` for one exercising the rule that a
    reference into an entity the reader does not model still *resolves*. `enum_literals` is the one
    order-sensitive collection in the projection, so it is content rather than shape.
    """
    other_interface = keys.get(OTHER_INTERFACE, keys.get(INTERFACE))
    everything = {
        COMPONENT: {
            "short_name": "EpbCtrl",
            "kind": "application",
            "ports": [keys.get(PORT), keys.get(OTHER_PORT)],
        },
        PORT: {
            "short_name": "EpbSwitchPos",
            "direction": "required",
            "interface_key": keys.get(INTERFACE),
            "owner_key": keys.get(COMPONENT),
        },
        OTHER_PORT: {
            "short_name": "EpbActrDiagRaw",
            "direction": "provided",
            "interface_key": other_interface,
            "owner_key": keys.get(COMPONENT),
        },
        INTERFACE: {
            "short_name": "EpbSwitchPosIf",
            "kind": "sender-receiver",
            "is_service": False,
            "data_elements": [
                {"short_name": "Pos", "type_key": keys.get(DATA_TYPE)},
                {"short_name": "Raw", "type_key": None},
            ],
        },
        OTHER_INTERFACE: {
            "short_name": "EpbActrDiagRawIf",
            "kind": "sender-receiver",
            "is_service": False,
            "data_elements": [],
        },
        DATA_TYPE: {
            "short_name": "EpbSwitchPosSt",
            "category": "VALUE",
            "compu_method_key": keys.get(COMPU_METHOD),
            "unit_key": unit_key,
        },
        COMPU_METHOD: {
            "short_name": "EpbSwitchPosSt",
            "category": "TEXTTABLE",
            "enum_literals": list(enum_literals),
        },
        CONNECTOR: {
            "short_name": "EpbSwitchPosConn",
            "kind": "assembly",
            "endpoints": [
                {
                    "role": "PROVIDER-IREF",
                    "component_key": keys.get(COMPONENT),
                    "port_key": keys.get(OTHER_PORT),
                },
                {
                    "role": "REQUESTER-IREF",
                    "component_key": keys.get(COMPONENT),
                    "port_key": keys.get(PORT),
                },
            ],
        },
        RUNNABLE: {
            "short_name": "EpbMain",
            "symbol": "Epb_Main",
            "owner_key": keys.get(COMPONENT),
        },
        EVENT: {
            "short_name": "EpbMainTimer",
            "kind": "timing",
            "runnable_key": keys.get(RUNNABLE),
            "period": "0.01",
            "owner_key": keys.get(COMPONENT),
        },
    }
    return {
        canonical_id: record for canonical_id, record in everything.items() if canonical_id in keys
    }


def identity_map(
    entries: Mapping[str, str],
    *,
    capability_id: str,
    reference_id: str = "widget",
    version: str = "1.0.0",
) -> identity_module.IdentityMap:
    """The authored `canonical_id` -> candidate-key binding, as Task 2's loader produces it.

    Through `build_identity_map` rather than by constructing an `IdentityMap` directly, so a fixture
    cannot express a map the loader would have refused -- two facts bound to one candidate key, in
    particular, which is the refusal that makes the reverse lookup a function at all.
    """
    return identity_module.build_identity_map(
        {
            "schema_version": "1",
            "reference_id": reference_id,
            "reference_version": version,
            "capability_id": capability_id,
            "entries": dict(entries),
        },
        capability_id=capability_id,
    )


def expected_projection(
    records: Mapping[str, Any],
    *,
    expected_keys: Mapping[str, str],
    capability_id: str,
    collections: Mapping[str, str] = COLLECTION_OF,
    reference_id: str = "widget",
    version: str = "1.0.0",
    fact_kind: str = "arxml-graph-entity",
    defects: Sequence[Any] = (),
    unknown_tags: Optional[Mapping[str, str]] = None,
) -> expected_module.ExpectedProjection:
    """An :class:`expected.ExpectedProjection` over `records`, keyed by `canonical_id`.

    Every entity carries the `source` tag `authored`, which is what the `canonical_id`s above name;
    a suite needing a second source writes its own projection rather than passing a flag, because
    "which document a fact came from" is one half of the join key and not a fixture detail.
    """
    return expected_module.ExpectedProjection(
        reference_id=reference_id,
        reference_version=version,
        capability_id=capability_id,
        fact_kind=fact_kind,
        entities={
            canonical_id: expected_module.ExpectedEntity(
                canonical_id=canonical_id,
                collection=collections[canonical_id],
                expected_key=expected_keys[canonical_id],
                source="authored",
                record=record,
            )
            for canonical_id, record in records.items()
        },
        defects=tuple(defects),
        unjoined_facts=(),
        dropped_keys=(),
        unknown_tags=dict(unknown_tags or {}),
    )


def duplicate_group(
    key: str,
    *,
    collections: Sequence[str] = ("ports",),
    occurrences: int = 2,
    record: Optional[Mapping[str, Any]] = None,
    with_provenance: bool = False,
) -> dict:
    """One `duplicate_entities` group, in the projection's own shape.

    Two, which is the minimum `duplicate_group`'s committed schema admits, unless `occurrences` says
    otherwise. `collections` is cycled across the occurrences, so a one-member sequence describes a
    key declared twice in one collection and a two-member one a key declared in two -- the case in
    which no single collection can be named for it.

    `with_provenance` adds the `path` and `location` a real reader stamps on every occurrence. It is
    a flag rather than always-on because one of the two suites that build these asserts on the
    *record* a group carries and the other on the count and the tags: a fixture carrying a line
    number no test reads is a fixture that invites one to be read.
    """
    body = {"short_name": "x"} if record is None else record
    return {
        "key": key,
        "occurrences": [
            {
                "collection": collections[index % len(collections)],
                "record": body,
                **(
                    {
                        "path": (f"/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[{index + 1}]/ELEMENTS[1]"),
                        "location": {"line": 4 + index, "column": 2},
                    }
                    if with_provenance
                    else {}
                ),
            }
            for index in range(occurrences)
        ],
    }


def write_yaml(path: Path, document: Any) -> Path:
    """`document` at `path`, creating the directories above it. `sort_keys=False` so a fixture reads
    in the order it was written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return path


def fact(canonical_id: str, *, tags: Sequence[str] = ("authored",), **extra: Any) -> dict:
    """One `arxml-graph-entity` manifest fact. The *tag* is what the join discriminates on."""
    return {
        "canonical_id": canonical_id,
        "fact_kind": "arxml-graph-entity",
        "layer": "architecture",
        "tags": list(tags),
        **extra,
    }


def synthetic_reference(
    root: Path,
    *,
    reference_id: str,
    capability_id: str,
    documents: Mapping[str, str],
    facts: Sequence[Mapping[str, Any]],
    collections: Mapping[str, str],
    sources: Mapping[str, str],
    coverage_exceptions: Sequence[Mapping[str, Any]] = (),
    fact_kind: str = "arxml-graph-entity",
    version: str = "1.0.0",
    capability_description: str = (
        "Compares a candidate architecture graph against this reference's own re-derived projection."
    ),
) -> Path:
    """A whole reference under `root`, returning the **contract** path.

    The contract is the only one of the four documents `compare` is pointed at: it names the
    manifest, and the join is found beside it by file name.

    `documents` maps a path relative to the reference root -- the same paths `sources` names -- onto
    the ARXML text to write there.
    """
    for relative_path, text in documents.items():
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    manifest_path = write_yaml(root / "contract" / "fact-manifest.yaml", {"facts": list(facts)})
    write_yaml(
        root / "contract" / "architecture-join.yaml",
        {
            "schema_version": "1",
            "reference_id": reference_id,
            "reference_version": version,
            "capability_id": capability_id,
            "fact_kind": fact_kind,
            "collections": dict(collections),
            "sources": dict(sources),
            "coverage_exceptions": [dict(entry) for entry in coverage_exceptions],
        },
    )
    return write_yaml(
        root / "contract" / "reference-project-contract.yaml",
        {
            "reference_id": reference_id,
            "version": version,
            "supported_layers": ["architecture"],
            "supported_input_classes": ["normal"],
            "oracle_capabilities": [
                {
                    "capability_id": capability_id,
                    "description": capability_description,
                    "compares_fact_kinds": [fact_kind],
                }
            ],
            "fact_manifest_ref": {
                "path": "contract/fact-manifest.yaml",
                "content_hash": "sha256:" + hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            },
        },
    )


def policy_document(
    *,
    capability_id: str,
    test_case_id: str,
    unexpected_entity_policy: str = "allow-listed",
    allow_list: Sequence[str] = (),
) -> dict:
    """The per-test policy input, as a document.

    A document rather than a written file, so that a caller can overwrite one of its top-level keys
    *after* it is built. That is not the same as passing a different argument here: replacing
    `test_case_id` on the finished document leaves `test_cases` keyed by the declared id, which is
    exactly the shape that makes "the run names a test case the policy does not declare"
    expressible; passing a different `test_case_id` in would key `test_cases` on it and declare it.
    """
    return {
        "schema_version": "1",
        "capability_id": capability_id,
        "test_case_id": test_case_id,
        "test_cases": {
            test_case_id: {
                "unexpected_entity_policy": unexpected_entity_policy,
                "allow_list": list(allow_list),
            }
        },
    }


def validation_record_document(
    *,
    documents: Mapping[str, Mapping[str, Any]],
    validator: Optional[Mapping[str, Any]],
    validated_at: str = "2026-08-21",
) -> dict:
    """An `arxml-schema-validation-record` over `documents`.

    `validator` is `None` for a run in which no validator was ever built -- the record's own schema
    forbids naming one that was not, and that is the shape a `validator-unavailable` block takes.
    """
    return {
        "schema_version": "1",
        "schema": {
            "entry": "AUTOSAR_00051.xsd",
            "release": "AUTOSAR R22-11",
            "source_label": "operator-local copy, not redistributed",
            "closure_digests": {},
        },
        "validator": None if validator is None else dict(validator),
        "validated_at": validated_at,
        "documents": {key: dict(entry) for key, entry in documents.items()},
    }


def document_entry(
    digest: str,
    *,
    outcome: str = "valid",
    reason: Optional[str] = None,
    violations: Sequence[Any] = (),
) -> dict:
    """One `documents` member of a validation record."""
    return {
        "document_digest": digest,
        "outcome": outcome,
        "reason": reason,
        "violations": list(violations),
    }
