"""Tests for `tools/assessment/reference_input_builder.py`'s materializer
slice: `materialize_payload` plus its two generic helpers, `_canonical_json_digest`
and `_resolve_json_pointer`.

Every fixture here is synthetic (hand-built `SelectionResult`-shaped dicts +
`source_docs`) -- no real EPB data, per the reference-neutrality discipline
`reference_input_builder.py` itself follows. The no-oracle-leak fixture
mirrors the *shape* of the real risk documented in the plan's Context
section: `canonical/test_vectors.yaml` interleaves `vector-stimulus`
(input) and `vector-expectation` (oracle) selectors in the same document.

Task 3 adds `build_reference_input_manifest`/`build_reference_input_package`
tests below (two synthetic fixture sets: a lower-level one for
`build_reference_input_manifest`'s own provenance-verification/negative
tests, and a full profile/RPC/fact-manifest/rules/source-docs one for the
atomic pipeline's call-chain tests) -- everything above this point exercises
only `materialize_payload` (Task 2).
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json

import pytest
import yaml

from tools.assessment import reference_input_builder as rib
from tools.assessment import schema as assessment_schema

PAYLOAD_SCHEMA_NAME = "reference-input-payload"
MANIFEST_SCHEMA_NAME = "reference-input-manifest"


def _digest(nodes) -> str:
    """Independent (non-module) reimplementation of the canonical-JSON
    digest, used to compute expected `content_digest` values for fixtures
    without relying on the module under test to grade its own homework."""
    canonical = json.dumps(nodes, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _input_fact(
    canonical_id: str,
    *,
    layer: str,
    fact_kind: str,
    path: str,
    selectors: list[str],
    nodes,
    content_digest: str | None = None,
    fact_role: str = "input",
) -> dict:
    return {
        "canonical_id": canonical_id,
        "layer": layer,
        "fact_kind": fact_kind,
        "fact_role": fact_role,
        "source": {"path": path, "selectors": list(selectors)},
        "content_digest": content_digest if content_digest is not None else _digest(nodes),
        "selectable": True,
        "selection_reason": "seed",
        "rule_ids": ["some-rule"],
    }


def _selection(input_facts: list[dict], held_back_oracle_facts: list[dict] | None = None) -> dict:
    return {
        "input_facts": input_facts,
        "held_back_oracle_facts": held_back_oracle_facts or [],
        "coverage_gaps": [],
        "blocking_issues": [],
        "selection_basis": {
            "layers_in_scope": [],
            "per_layer_operations": {},
            "selection_rules": {
                "id": "test-rules",
                "version": "0.0.0",
                "content_hash": _digest([]),
            },
        },
    }


# --------------------------------------------------------------------------
# _resolve_json_pointer
# --------------------------------------------------------------------------


def test_resolve_json_pointer_resolves_nested_dict_and_list():
    doc = {"a": [{"b": 1}, {"b": 2}]}
    assert rib._resolve_json_pointer(doc, "/a/0/b") == 1
    assert rib._resolve_json_pointer(doc, "/a/1/b") == 2


def test_resolve_json_pointer_rejects_non_slash_prefix():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a": 1}, "a")


def test_resolve_json_pointer_rejects_missing_key():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a": 1}, "/b")


def test_resolve_json_pointer_rejects_out_of_range_index():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a": [1]}, "/a/5")


def test_resolve_json_pointer_rejects_leading_zero_index():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a": [1, 2]}, "/a/01")


def test_resolve_json_pointer_rejects_descend_into_leaf():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a": 1}, "/a/b")


def test_resolve_json_pointer_handles_escape_sequences():
    doc = {"a/b": {"c~d": "value"}}
    assert rib._resolve_json_pointer(doc, "/a~1b/c~0d") == "value"


def test_resolve_json_pointer_rejects_invalid_escape_sequence():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a~2b": 1}, "/a~2b")


def test_resolve_json_pointer_rejects_non_integer_list_index():
    with pytest.raises(rib.ReferenceInputBuildError):
        rib._resolve_json_pointer({"a": [1, 2]}, "/a/x")


# --------------------------------------------------------------------------
# _canonical_json_digest
# --------------------------------------------------------------------------


def test_canonical_json_digest_is_sha256_prefixed_and_deterministic():
    nodes = [{"b": 2, "a": 1}]
    digest = rib._canonical_json_digest(nodes)
    assert digest.startswith("sha256:")
    assert len(digest) == len("sha256:") + 64
    assert digest == rib._canonical_json_digest([{"a": 1, "b": 2}])  # key order irrelevant


def test_canonical_json_digest_matches_hand_computed_value():
    nodes = [{"x": 1}]
    expected = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(nodes, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()
    )
    assert rib._canonical_json_digest(nodes) == expected


@pytest.mark.parametrize(
    "nodes",
    [
        [{"a": 1, "b": [1, 2, 3], "c": None, "d": True, "e": 1.5}],
        [{"unicode": "café éè", "nested": {"z": 9, "a": 8}}],
        [{"list_of_lists": [[1, 2], [3, {"k": "v"}]]}],
        [],
        [1, "two", 3.0, None, False],
    ],
)
def test_canonical_json_digest_cross_checked_against_epb_manifest_builder(nodes):
    """Decision #5 (drift guard): this module reimplements
    `epb_manifest_builder.compute_content_digest`'s algorithm rather than
    importing `tools.harness` -- this is the one test file allowed to
    import it, solely to assert byte-equal digests and catch any future
    divergence between the two implementations."""
    from tools.harness import epb_manifest_builder

    assert rib._canonical_json_digest(nodes) == epb_manifest_builder.compute_content_digest(nodes)


# --------------------------------------------------------------------------
# materialize_payload -- basic resolution
# --------------------------------------------------------------------------


def test_materialize_payload_resolves_selected_input_selectors():
    doc = {"requirements": [{"id": "REQ-1", "text": "shall do the thing"}]}
    fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1", "text": "shall do the thing"}],
    )
    selection = _selection([fact])
    payload = rib.materialize_payload(
        selection,
        {"canonical/requirements.yaml": doc},
        reference_id="widget",
        version="1.0.0",
    )
    assert payload["reference_id"] == "widget"
    assert payload["version"] == "1.0.0"
    assert len(payload["entries"]) == 1
    entry = payload["entries"][0]
    assert entry["canonical_id"] == "requirements:requirement:REQ-1"
    assert entry["layer"] == "requirements"
    assert entry["fact_kind"] == "requirement"
    assert entry["nodes"] == [{"id": "REQ-1", "text": "shall do the thing"}]
    assert entry["content_digest"] == fact["content_digest"]


def test_materialize_payload_entries_sorted_by_canonical_id():
    doc = {"a": 1, "b": 2, "c": 3}
    facts = [
        _input_fact(
            "requirements:requirement:REQ-Z",
            layer="requirements",
            fact_kind="requirement",
            path="src.yaml",
            selectors=["/a"],
            nodes=[1],
        ),
        _input_fact(
            "requirements:requirement:REQ-A",
            layer="requirements",
            fact_kind="requirement",
            path="src.yaml",
            selectors=["/b"],
            nodes=[2],
        ),
        _input_fact(
            "requirements:requirement:REQ-M",
            layer="requirements",
            fact_kind="requirement",
            path="src.yaml",
            selectors=["/c"],
            nodes=[3],
        ),
    ]
    payload = rib.materialize_payload(
        _selection(facts), {"src.yaml": doc}, reference_id="widget", version="1.0.0"
    )
    assert [e["canonical_id"] for e in payload["entries"]] == [
        "requirements:requirement:REQ-A",
        "requirements:requirement:REQ-M",
        "requirements:requirement:REQ-Z",
    ]


def test_materialize_payload_empty_input_facts_produces_empty_entries():
    payload = rib.materialize_payload(_selection([]), {}, reference_id="widget", version="1.0.0")
    assert payload == {"reference_id": "widget", "version": "1.0.0", "entries": []}


def test_materialize_payload_nodes_are_ordered_by_selector_order():
    doc = {"vectors": [{"ticks": [{"inputs": {"a": 1}}, {"inputs": {"a": 2}}]}]}
    fact = _input_fact(
        "verification:vector-stimulus:V1/stimulus",
        layer="verification",
        fact_kind="vector-stimulus",
        path="canonical/test_vectors.yaml",
        selectors=["/vectors/0/ticks/0/inputs", "/vectors/0/ticks/1/inputs"],
        nodes=[{"a": 1}, {"a": 2}],
    )
    payload = rib.materialize_payload(
        _selection([fact]),
        {"canonical/test_vectors.yaml": doc},
        reference_id="widget",
        version="1.0.0",
    )
    assert payload["entries"][0]["nodes"] == [{"a": 1}, {"a": 2}]


# --------------------------------------------------------------------------
# materialize_payload -- digest recomputation
# --------------------------------------------------------------------------


def test_materialize_payload_recomputed_digest_equals_origin_content_digest():
    doc = {"contracts": [{"id": "C1", "symbol": "sym"}]}
    fact = _input_fact(
        "implementation:contract:C1",
        layer="implementation",
        fact_kind="contract",
        path="canonical/contracts.yaml",
        selectors=["/contracts/0"],
        nodes=[{"id": "C1", "symbol": "sym"}],
    )
    payload = rib.materialize_payload(
        _selection([fact]),
        {"canonical/contracts.yaml": doc},
        reference_id="widget",
        version="1.0.0",
    )
    assert payload["entries"][0]["content_digest"] == fact["content_digest"]
    assert payload["entries"][0]["content_digest"] == rib._canonical_json_digest(
        payload["entries"][0]["nodes"]
    )


def test_materialize_payload_fails_closed_on_content_digest_mismatch():
    doc = {"contracts": [{"id": "C1", "symbol": "sym"}]}
    fact = _input_fact(
        "implementation:contract:C1",
        layer="implementation",
        fact_kind="contract",
        path="canonical/contracts.yaml",
        selectors=["/contracts/0"],
        nodes=[{"id": "C1", "symbol": "sym"}],
        content_digest="sha256:" + "0" * 64,  # deliberately wrong
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.materialize_payload(
            _selection([fact]),
            {"canonical/contracts.yaml": doc},
            reference_id="widget",
            version="1.0.0",
        )


# --------------------------------------------------------------------------
# materialize_payload -- fail-closed cases
# --------------------------------------------------------------------------


def test_materialize_payload_fails_closed_on_non_resolving_selector():
    doc = {"requirements": [{"id": "REQ-1"}]}
    fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/99"],
        nodes=[{"id": "REQ-1"}],
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.materialize_payload(
            _selection([fact]),
            {"canonical/requirements.yaml": doc},
            reference_id="widget",
            version="1.0.0",
        )


def test_materialize_payload_fails_closed_on_missing_source_document():
    fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1"}],
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.materialize_payload(_selection([fact]), {}, reference_id="widget", version="1.0.0")


def test_materialize_payload_rejects_non_input_fact_role():
    fact = _input_fact(
        "verification:vector-expectation:V1/expected",
        layer="verification",
        fact_kind="vector-expectation",
        path="canonical/test_vectors.yaml",
        selectors=["/vectors/0/ticks/0/state"],
        nodes=[{"s": 1}],
        fact_role="expected-output",
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.materialize_payload(
            _selection([fact]),
            {"canonical/test_vectors.yaml": {"vectors": [{"ticks": [{"state": {"s": 1}}]}]}},
            reference_id="widget",
            version="1.0.0",
        )


# --------------------------------------------------------------------------
# materialize_payload -- ARXML-shaped selectors
# --------------------------------------------------------------------------


def test_materialize_payload_arxml_selector_without_resolver_raises():
    fact = _input_fact(
        "architecture:port:extracted/Epb/EpbActrFltSt",
        layer="architecture",
        fact_kind="port",
        path="arch/Epb_ConfigI.arxml",
        selectors=["P-PORT-PROTOTYPE/Epb/EpbActrFltSt"],
        nodes=[{"name": "EpbActrFltSt"}],
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.materialize_payload(_selection([fact]), {}, reference_id="widget", version="1.0.0")


def test_materialize_payload_arxml_selector_uses_supplied_resolver():
    node = {"name": "EpbActrFltSt", "kind": "port"}
    fact = _input_fact(
        "architecture:port:extracted/Epb/EpbActrFltSt",
        layer="architecture",
        fact_kind="port",
        path="arch/Epb_ConfigI.arxml",
        selectors=["P-PORT-PROTOTYPE/Epb/EpbActrFltSt"],
        nodes=[node],
    )

    calls = []

    def resolver(path: str, selector: str):
        calls.append((path, selector))
        return node

    payload = rib.materialize_payload(
        _selection([fact]),
        {},
        reference_id="widget",
        version="1.0.0",
        arxml_resolver=resolver,
    )
    assert payload["entries"][0]["nodes"] == [node]
    assert calls == [("arch/Epb_ConfigI.arxml", "P-PORT-PROTOTYPE/Epb/EpbActrFltSt")]


# --------------------------------------------------------------------------
# materialize_payload -- payload does not alias mutable source state
# --------------------------------------------------------------------------


def test_materialize_payload_does_not_alias_source_docs():
    """Regression test: resolved nodes must be deep-copied, not stored by
    reference. Mutating `source_docs` after the call must not affect the
    already-returned payload's `nodes` (which would otherwise silently
    invalidate the payload's own already-computed `content_digest`, and, in
    the full pipeline, `manifest["payload_ref"]["content_hash"]`)."""
    doc = {"requirements": [{"id": "REQ-1", "text": "shall do the thing"}]}
    fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1", "text": "shall do the thing"}],
    )
    source_docs = {"canonical/requirements.yaml": doc}
    payload = rib.materialize_payload(
        _selection([fact]), source_docs, reference_id="widget", version="1.0.0"
    )
    original_nodes = copy.deepcopy(payload["entries"][0]["nodes"])
    original_digest = payload["entries"][0]["content_digest"]

    # Mutate the source document in place, after materialize_payload has
    # already returned.
    doc["requirements"][0]["text"] = "MUTATED AFTER BUILD"
    doc["requirements"][0]["extra"] = "also mutated"

    assert payload["entries"][0]["nodes"] == original_nodes
    assert rib._canonical_json_digest(payload["entries"][0]["nodes"]) == original_digest


def test_materialize_payload_does_not_alias_arxml_resolver_return_value():
    """Same regression as above, for the `arxml_resolver` path: mutating the
    node object the resolver returned, after the call, must not affect the
    already-returned payload."""
    node = {"name": "EpbActrFltSt", "kind": "port"}
    fact = _input_fact(
        "architecture:port:extracted/Epb/EpbActrFltSt",
        layer="architecture",
        fact_kind="port",
        path="arch/Epb_ConfigI.arxml",
        selectors=["P-PORT-PROTOTYPE/Epb/EpbActrFltSt"],
        nodes=[node],
    )

    def resolver(path: str, selector: str):
        return node

    payload = rib.materialize_payload(
        _selection([fact]), {}, reference_id="widget", version="1.0.0", arxml_resolver=resolver
    )
    original_nodes = copy.deepcopy(payload["entries"][0]["nodes"])
    original_digest = payload["entries"][0]["content_digest"]

    node["kind"] = "MUTATED AFTER BUILD"

    assert payload["entries"][0]["nodes"] == original_nodes
    assert rib._canonical_json_digest(payload["entries"][0]["nodes"]) == original_digest


# --------------------------------------------------------------------------
# materialize_payload -- no-oracle-leak (mirrors test_vectors.yaml's shape)
# --------------------------------------------------------------------------


def test_materialize_payload_no_oracle_leak_from_shared_source_document():
    """Mirrors the concrete risk in the plan's Context section:
    `canonical/test_vectors.yaml`-shaped source with stimulus (input) and
    expectation (oracle) selectors pointing into the same document. Only
    the input selectors may appear in the payload -- the oracle content
    (`state`/`outputs`) must never appear anywhere in the output, even
    though `held_back_oracle_facts` is present on the `SelectionResult`
    passed in (Decision #5 -- shared-source-file leak)."""
    doc = {
        "vectors": [
            {
                "id": "V1",
                "ticks": [
                    {
                        "inputs": {"brake_request": True},
                        "state": {"mode": "engaged"},  # oracle only
                        "outputs": {"actuator": "apply"},  # oracle only
                    },
                    {
                        "inputs": {"brake_request": False},
                        "state": {"mode": "released"},  # oracle only
                        "outputs": {"actuator": "release"},  # oracle only
                    },
                ],
            }
        ]
    }
    path = "canonical/test_vectors.yaml"
    stimulus_selectors = ["/vectors/0/ticks/0/inputs", "/vectors/0/ticks/1/inputs"]
    stimulus_nodes = [{"brake_request": True}, {"brake_request": False}]
    stimulus_fact = _input_fact(
        "verification:vector-stimulus:V1/stimulus",
        layer="verification",
        fact_kind="vector-stimulus",
        path=path,
        selectors=stimulus_selectors,
        nodes=stimulus_nodes,
    )

    expectation_selectors = [
        "/vectors/0/ticks/0/state",
        "/vectors/0/ticks/0/outputs",
        "/vectors/0/ticks/1/state",
        "/vectors/0/ticks/1/outputs",
    ]
    expectation_nodes = [
        {"mode": "engaged"},
        {"actuator": "apply"},
        {"mode": "released"},
        {"actuator": "release"},
    ]
    expectation_fact = _input_fact(
        "verification:vector-expectation:V1/expected",
        layer="verification",
        fact_kind="vector-expectation",
        path=path,
        selectors=expectation_selectors,
        nodes=expectation_nodes,
        fact_role="expected-output",
    )
    expectation_fact["dependencies"] = [stimulus_fact["canonical_id"]]
    expectation_fact["comparing_capability_ids"] = ["some-capability"]

    selection = _selection([stimulus_fact], held_back_oracle_facts=[expectation_fact])

    payload = rib.materialize_payload(
        selection, {path: doc}, reference_id="widget", version="1.0.0"
    )

    assert len(payload["entries"]) == 1
    entry = payload["entries"][0]
    assert entry["canonical_id"] == "verification:vector-stimulus:V1/stimulus"
    assert entry["nodes"] == stimulus_nodes

    serialized = json.dumps(payload)
    for oracle_marker in ("engaged", "released", "apply", "release", "actuator", "mode"):
        assert oracle_marker not in serialized
    assert "verification:vector-expectation:V1/expected" not in serialized


# --------------------------------------------------------------------------
# materialize_payload -- determinism + schema validity
# --------------------------------------------------------------------------


def test_materialize_payload_is_deterministic():
    doc = {"requirements": [{"id": "REQ-1"}]}
    fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1"}],
    )
    selection = _selection([fact])
    source_docs = {"canonical/requirements.yaml": doc}
    payload_1 = rib.materialize_payload(
        copy.deepcopy(selection),
        copy.deepcopy(source_docs),
        reference_id="widget",
        version="1.0.0",
    )
    payload_2 = rib.materialize_payload(
        copy.deepcopy(selection),
        copy.deepcopy(source_docs),
        reference_id="widget",
        version="1.0.0",
    )
    assert payload_1 == payload_2
    assert json.dumps(payload_1, sort_keys=True) == json.dumps(payload_2, sort_keys=True)


def test_materialize_payload_output_is_schema_valid():
    doc = {"requirements": [{"id": "REQ-1"}], "contracts": [{"id": "C1"}]}
    facts = [
        _input_fact(
            "requirements:requirement:REQ-1",
            layer="requirements",
            fact_kind="requirement",
            path="src.yaml",
            selectors=["/requirements/0"],
            nodes=[{"id": "REQ-1"}],
        ),
        _input_fact(
            "implementation:contract:C1",
            layer="implementation",
            fact_kind="contract",
            path="src.yaml",
            selectors=["/contracts/0"],
            nodes=[{"id": "C1"}],
        ),
    ]
    payload = rib.materialize_payload(
        _selection(facts), {"src.yaml": doc}, reference_id="widget", version="1.0.0"
    )
    result = assessment_schema.validate_data(
        payload, PAYLOAD_SCHEMA_NAME, source_label="<materialize_payload output>"
    )
    assert result.ok, result.format_report()


def test_materialize_payload_output_schema_valid_when_empty():
    payload = rib.materialize_payload(_selection([]), {}, reference_id="widget", version="1.0.0")
    result = assessment_schema.validate_data(
        payload, PAYLOAD_SCHEMA_NAME, source_label="<materialize_payload empty output>"
    )
    assert result.ok, result.format_report()


# ==========================================================================
# build_reference_input_manifest (Task 3) -- lower-level builder unit +
# provenance tests. Synthetic `SelectionResult` + `source_manifest` +
# `rpc` + `payload`, mirroring the materializer tests' reference-neutrality
# discipline: no real EPB data (that is Task 4's job).
# ==========================================================================


def _strip_selection_only_fields(fact: dict) -> dict:
    """A `SelectionResult.input_facts[]` entry carries `selection_reason`/
    `rule_ids` (added by `reference_selector.select_scoped_facts`) on top of
    the plain reference-fact-manifest fact fields -- strip them to get back
    the manifest-shaped fact `source_manifest["facts"][]` expects
    (`reference-fact-manifest.schema.json`'s `fact` def is
    `unevaluatedProperties: false` and does not allow either)."""
    return {k: v for k, v in fact.items() if k not in ("selection_reason", "rule_ids")}


def _builder_scenario():
    """One self-consistent `(selection, rpc, source_manifest,
    source_manifest_bytes, payload)` tuple: a single selected `requirement`
    input fact, its origin fact in `source_manifest`, an `rpc` whose
    `fact_manifest_ref.content_hash` genuinely hashes `source_manifest_bytes`,
    and the fact's materialized `payload`. Individual tests copy and tamper
    one element to exercise a specific negative path."""
    doc = {"requirements": [{"id": "REQ-1", "text": "shall do the thing"}]}
    fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1", "text": "shall do the thing"}],
    )
    selection = _selection([fact])
    source_manifest = {
        "reference_id": "widget",
        "version": "1.0.0",
        "facts": [_strip_selection_only_fields(fact)],
        "suite_variants": [],
    }
    source_manifest_bytes = json.dumps(source_manifest, sort_keys=True).encode("utf-8")
    content_hash = "sha256:" + hashlib.sha256(source_manifest_bytes).hexdigest()
    rpc = {
        "reference_id": "widget",
        "version": "1.0.0",
        "supported_layers": ["requirements"],
        "supported_input_classes": ["normal"],
        "oracle_capabilities": [],
        "fact_manifest_ref": {"path": "contract/fact-manifest.yaml", "content_hash": content_hash},
    }
    payload = rib.materialize_payload(
        selection, {"canonical/requirements.yaml": doc}, reference_id="widget", version="1.0.0"
    )
    return selection, rpc, source_manifest, source_manifest_bytes, payload


def _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload, **overrides):
    kwargs = dict(
        profile_id="profile-1",
        reference_id="widget",
        version="1.0.0",
        rpc=rpc,
        source_manifest=source_manifest,
        source_manifest_bytes=source_manifest_bytes,
        payload=payload,
    )
    kwargs.update(overrides)
    return rib.build_reference_input_manifest(selection, **kwargs)


def test_build_reference_input_manifest_happy_path_is_schema_valid_and_bound():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    manifest = _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)

    assert manifest["reference_id"] == "widget"
    assert manifest["version"] == "1.0.0"
    assert manifest["scope_ref"]["profile_id"] == "profile-1"
    assert manifest["source_manifest_ref"] == {
        "path": "contract/fact-manifest.yaml",
        "content_hash": rpc["fact_manifest_ref"]["content_hash"],
    }
    assert manifest["rpc_ref"] == {"reference_id": "widget", "version": "1.0.0"}
    assert manifest["payload_ref"]["content_hash"] == rib._canonical_json_digest(payload)
    assert manifest["selected_facts"] == [
        {
            "canonical_id": "requirements:requirement:REQ-1",
            "layer": "requirements",
            "fact_kind": "requirement",
            "content_digest": payload["entries"][0]["content_digest"],
            "payload_ref": "requirements:requirement:REQ-1",
        }
    ]
    assert manifest["payload_entries"] == [
        {
            "canonical_id": "requirements:requirement:REQ-1",
            "content_digest": payload["entries"][0]["content_digest"],
        }
    ]
    assert manifest["coverage_gaps"] == []
    assert "held_back_oracle_facts" not in manifest
    assert "blocking_issues" not in manifest

    result = assessment_schema.validate_data(
        manifest, MANIFEST_SCHEMA_NAME, source_label="<build_reference_input_manifest output>"
    )
    assert result.ok, result.format_report()


def test_build_reference_input_manifest_raises_on_blocking_issues():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    selection = copy.deepcopy(selection)
    selection["blocking_issues"] = [{"issue_type": "some-issue", "reason": "synthetic"}]
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_fails_closed_on_mismatched_source_bytes():
    selection, rpc, source_manifest, _source_manifest_bytes, payload = _builder_scenario()
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(
            selection,
            rpc,
            source_manifest,
            b"these are not the real source manifest bytes",
            payload,
        )


def test_build_reference_input_manifest_fails_closed_on_mismatched_rpc_identity():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    tampered_rpc = {**rpc, "reference_id": "some-other-reference"}
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, tampered_rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_fails_closed_on_mismatched_selected_fact_path():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    selection = copy.deepcopy(selection)
    selection["input_facts"][0]["source"]["path"] = "canonical/tampered.yaml"
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_fails_closed_on_selected_fact_missing_from_source():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    selection = copy.deepcopy(selection)
    selection["input_facts"][0]["canonical_id"] = "requirements:requirement:REQ-UNKNOWN"
    payload = copy.deepcopy(payload)
    payload["entries"][0]["canonical_id"] = "requirements:requirement:REQ-UNKNOWN"
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_selected_fact_not_fact_role_input():
    """Defense-in-depth (Decision #4): even when a selected fact matches
    `source_manifest` exactly on every field including `fact_role`, a
    `fact_role` other than `input` must still be rejected --
    `_verify_selected_facts_against_source_manifest` checks this
    independently rather than trusting that `SelectionResult.input_facts`
    is always input-only."""
    oracle_fact = _input_fact(
        "requirements:requirement:REQ-1-oracle",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1", "text": "shall do the thing"}],
        fact_role="expected-output",
    )
    selection = _selection([oracle_fact])
    source_manifest = {
        "reference_id": "widget",
        "version": "1.0.0",
        "facts": [_strip_selection_only_fields(oracle_fact)],
        "suite_variants": [],
    }
    source_manifest_bytes = json.dumps(source_manifest, sort_keys=True).encode("utf-8")
    content_hash = "sha256:" + hashlib.sha256(source_manifest_bytes).hexdigest()
    rpc = {
        "reference_id": "widget",
        "version": "1.0.0",
        "supported_layers": ["requirements"],
        "supported_input_classes": ["normal"],
        "oracle_capabilities": [],
        "fact_manifest_ref": {"path": "contract/fact-manifest.yaml", "content_hash": content_hash},
    }
    payload = {
        "reference_id": "widget",
        "version": "1.0.0",
        "entries": [
            {
                "canonical_id": "requirements:requirement:REQ-1-oracle",
                "layer": "requirements",
                "fact_kind": "requirement",
                "nodes": [{"id": "REQ-1", "text": "shall do the thing"}],
                "content_digest": oracle_fact["content_digest"],
            }
        ],
    }
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_duplicate_canonical_id_in_selected_facts():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    selection = copy.deepcopy(selection)
    selection["input_facts"].append(copy.deepcopy(selection["input_facts"][0]))
    source_manifest = copy.deepcopy(source_manifest)
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_duplicate_canonical_id_in_payload_entries():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    payload = copy.deepcopy(payload)
    payload["entries"].append(copy.deepcopy(payload["entries"][0]))
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_extra_payload_entry():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    payload = copy.deepcopy(payload)
    extra_nodes = [{"id": "REQ-EXTRA"}]
    payload["entries"].append(
        {
            "canonical_id": "requirements:requirement:REQ-EXTRA",
            "layer": "requirements",
            "fact_kind": "requirement",
            "nodes": extra_nodes,
            "content_digest": rib._canonical_json_digest(extra_nodes),
        }
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_fails_closed_on_missing_payload_entry():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    payload = copy.deepcopy(payload)
    payload["entries"] = []
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_fails_closed_on_payload_entry_digest_mismatch():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    payload = copy.deepcopy(payload)
    payload["entries"][0]["content_digest"] = "sha256:" + "0" * 64
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_payload_entry_nodes_tampered_with_stale_digest():
    """Regression test: a tampered payload can carry altered/oracle
    `nodes` while leaving the `content_digest` field untouched at its
    original (still-matching-the-selected-fact) value. Comparing only the
    two *declared* digest fields to each other (payload entry's vs.
    selected fact's) would not catch this -- the entry's own digest must be
    independently recomputed from `entry["nodes"]`."""
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    payload = copy.deepcopy(payload)
    payload["entries"][0]["nodes"] = [{"id": "REQ-1", "text": "TAMPERED / OUT-OF-BAND CONTENT"}]
    # content_digest deliberately left untouched -- still equal to the
    # selected fact's origin content_digest.
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_source_manifest_not_parsed_from_bytes():
    """Regression test: `source_manifest_bytes` hashing to the RPC's
    declared `content_hash` only proves the bytes are genuine -- it does
    not prove `source_manifest` (the dict every check in this function runs
    against) was actually parsed from those bytes. Here the one selected
    fact is left untouched in `source_manifest` (so the existing per-fact
    verification would happily pass it), but an unrelated fact is injected
    into the dict that is not present in the byte-for-byte-identical
    `source_manifest_bytes` -- proving the dict and the bytes have drifted
    apart must be caught independently of any per-fact check."""
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    tampered_source_manifest = copy.deepcopy(source_manifest)
    tampered_source_manifest["facts"].append(
        {
            "canonical_id": "requirements:requirement:REQ-INJECTED",
            "layer": "requirements",
            "fact_kind": "requirement",
            "fact_role": "input",
            "source": {
                "path": "canonical/requirements.yaml",
                "selectors": ["/requirements/0"],
            },
            "content_digest": rib._canonical_json_digest(
                [{"id": "REQ-1", "text": "shall do the thing"}]
            ),
        }
    )
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, tampered_source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_rejects_source_manifest_with_unparseable_bytes():
    selection, rpc, source_manifest, _source_manifest_bytes, payload = _builder_scenario()
    # A source_manifest_bytes value that hashes to whatever the RPC
    # declares (recompute the RPC to match) but is not valid YAML/JSON.
    unparseable_bytes = b"{ this is : not, valid yaml or json"
    rpc = {
        **rpc,
        "fact_manifest_ref": {
            **rpc["fact_manifest_ref"],
            "content_hash": "sha256:" + hashlib.sha256(unparseable_bytes).hexdigest(),
        },
    }
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, unparseable_bytes, payload)


def test_build_reference_input_manifest_fails_closed_on_mismatched_payload_identity():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    payload = {**payload, "reference_id": "not-widget"}
    with pytest.raises(rib.ReferenceInputBuildError):
        _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)


def test_build_reference_input_manifest_coverage_gaps_stripped_to_schema_shape():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    selection = copy.deepcopy(selection)
    selection["coverage_gaps"] = [
        {
            "rule_id": "traceability-build",
            "claim": {"layer": "traceability", "operation": "build"},
            "reason": "no reference fact kind corresponds to building the traceability layer",
        }
    ]
    manifest = _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)
    assert manifest["coverage_gaps"] == [
        {
            "claim": {"layer": "traceability", "operation": "build"},
            "reason": "no reference fact kind corresponds to building the traceability layer",
        }
    ]


def test_build_reference_input_manifest_is_deterministic():
    selection, rpc, source_manifest, source_manifest_bytes, payload = _builder_scenario()
    first = _build_manifest(
        copy.deepcopy(selection), rpc, source_manifest, source_manifest_bytes, payload
    )
    second = _build_manifest(
        copy.deepcopy(selection), rpc, source_manifest, source_manifest_bytes, payload
    )
    assert first == second
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_build_reference_input_manifest_never_carries_oracle_data():
    doc = {"requirements": [{"id": "REQ-1", "text": "shall do the thing"}]}
    input_fact = _input_fact(
        "requirements:requirement:REQ-1",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1", "text": "shall do the thing"}],
    )
    oracle_fact = _input_fact(
        "requirements:requirement:REQ-1-oracle",
        layer="requirements",
        fact_kind="requirement",
        path="canonical/requirements.yaml",
        selectors=["/requirements/0"],
        nodes=[{"id": "REQ-1", "text": "shall do the thing"}],
        fact_role="expected-output",
    )
    selection = _selection([input_fact], held_back_oracle_facts=[oracle_fact])
    source_manifest = {
        "reference_id": "widget",
        "version": "1.0.0",
        "facts": [
            _strip_selection_only_fields(input_fact),
            _strip_selection_only_fields(oracle_fact),
        ],
        "suite_variants": [],
    }
    source_manifest_bytes = json.dumps(source_manifest, sort_keys=True).encode("utf-8")
    content_hash = "sha256:" + hashlib.sha256(source_manifest_bytes).hexdigest()
    rpc = {
        "reference_id": "widget",
        "version": "1.0.0",
        "supported_layers": ["requirements"],
        "supported_input_classes": ["normal"],
        "oracle_capabilities": [],
        "fact_manifest_ref": {"path": "contract/fact-manifest.yaml", "content_hash": content_hash},
    }
    payload = rib.materialize_payload(
        selection, {"canonical/requirements.yaml": doc}, reference_id="widget", version="1.0.0"
    )
    manifest = _build_manifest(selection, rpc, source_manifest, source_manifest_bytes, payload)

    serialized = json.dumps(manifest)
    assert "requirements:requirement:REQ-1-oracle" not in serialized
    assert "expected-output" not in serialized
    assert all(
        fact["canonical_id"] != oracle_fact["canonical_id"] for fact in manifest["selected_facts"]
    )


# ==========================================================================
# build_reference_input_package (Task 3) -- the atomic public pipeline.
# Full synthetic profile/RPC/fact-manifest/rules/source-docs set. Real-EPB
# integration is Task 4's job.
# ==========================================================================


def _valid_profile(*, profile_id="test-profile", layer="requirements", operation="create"):
    return {
        "profile_id": profile_id,
        "sut_identity": {"name": "Test SUT"},
        "configuration_baseline": {"summary": "single fixed configuration"},
        "system_boundary": {"summary": "the whole SUT"},
        "use_cases": [
            {
                "use_case_id": "UC-1",
                "title": "Primary use case",
                "lifecycle_stage": "development",
                "users": ["engineer"],
                "inputs": ["requirement"],
                "outputs": ["artifact"],
                "consequence_of_error": "rework",
                "target_asil": "QM",
                "prohibited_uses": [],
            }
        ],
        "authority_map": [],
        "ownership_map": {"summary": "vendor-owned"},
        "authoritative_sources": {"summary": "vendor docs"},
        "ai_model_agent_boundary": {"summary": "n/a"},
        "deterministic_validators": {"summary": "n/a"},
        "failure_behavior_notes": {"summary": "n/a"},
        "evidence_log_accessibility": {"summary": "n/a"},
        "recovery_and_reproducibility": {"summary": "n/a"},
        "identity_conventions": {"summary": "n/a"},
        "licenses_and_dependencies": {"summary": "n/a"},
        "layers": [
            {
                "layer": layer,
                "operations": [
                    {
                        "operation": operation,
                        "applicable": True,
                        "mandatory": True,
                        "use_case_refs": [],
                        "paths": [],
                    }
                ],
            }
        ],
    }


def _rules_catalog(*, layer="requirements", operation="create", fact_kinds=("requirement",)):
    return {
        "catalog": {"id": "test-rules", "version": "0.0.0"},
        "rules": [
            {
                "rule_id": f"{layer}-{operation}",
                "claim": {"layer": layer, "operation": operation},
                "seed_selectors": [{"layers": [layer], "fact_kinds": list(fact_kinds)}],
            }
        ],
    }


def _unsupported_rules_catalog(*, layer="requirements", operation="create"):
    return {
        "catalog": {"id": "test-rules-unsupported", "version": "0.0.0"},
        "rules": [
            {
                "rule_id": f"{layer}-{operation}-unsupported",
                "claim": {"layer": layer, "operation": operation},
                "unsupported": {"reason": "synthetic: this rules catalog selects nothing"},
            }
        ],
    }


def _pipeline_scenario():
    doc = {"requirements": [{"id": "REQ-1", "text": "shall do the thing"}]}
    nodes = [{"id": "REQ-1", "text": "shall do the thing"}]
    fact = {
        "canonical_id": "requirements:requirement:REQ-1",
        "layer": "requirements",
        "fact_kind": "requirement",
        "fact_role": "input",
        "source": {"path": "canonical/requirements.yaml", "selectors": ["/requirements/0"]},
        "content_digest": rib._canonical_json_digest(nodes),
        "selectable": True,
    }
    fact_manifest = {
        "reference_id": "widget",
        "version": "1.0.0",
        "facts": [fact],
        "suite_variants": [],
    }
    fact_manifest_bytes = json.dumps(fact_manifest, sort_keys=True).encode("utf-8")
    fact_manifest_hash = "sha256:" + hashlib.sha256(fact_manifest_bytes).hexdigest()
    rpc = {
        "reference_id": "widget",
        "version": "1.0.0",
        "supported_layers": ["requirements"],
        "supported_input_classes": ["normal"],
        "oracle_capabilities": [],
        "fact_manifest_ref": {
            "path": "contract/fact-manifest.yaml",
            "content_hash": fact_manifest_hash,
        },
    }
    profile = _valid_profile()
    rules = _rules_catalog()
    source_docs = {"canonical/requirements.yaml": doc}
    return profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs


def test_build_reference_input_package_happy_path_is_schema_valid_and_bound():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()

    manifest, payload = rib.build_reference_input_package(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
    )

    assert manifest["reference_id"] == fact_manifest["reference_id"]
    assert manifest["version"] == fact_manifest["version"]
    assert manifest["scope_ref"]["profile_id"] == profile["profile_id"]
    assert payload["reference_id"] == fact_manifest["reference_id"]
    assert payload["version"] == fact_manifest["version"]
    assert [entry["canonical_id"] for entry in payload["entries"]] == [
        "requirements:requirement:REQ-1"
    ]

    manifest_result = assessment_schema.validate_data(
        manifest, MANIFEST_SCHEMA_NAME, source_label="<build_reference_input_package manifest>"
    )
    assert manifest_result.ok, manifest_result.format_report()
    payload_result = assessment_schema.validate_data(
        payload, PAYLOAD_SCHEMA_NAME, source_label="<build_reference_input_package payload>"
    )
    assert payload_result.ok, payload_result.format_report()


def test_build_reference_input_package_has_no_selection_result_parameter():
    """Decision #2 (Problem #2): the public boundary structurally removes
    the "mismatched-rules/scope selection injected from outside" attack --
    there is no parameter through which a caller could hand in a pre-built
    `SelectionResult`."""
    params = inspect.signature(rib.build_reference_input_package).parameters
    assert "selection" not in params
    assert "selection_result" not in params
    assert set(params) == {
        "profile",
        "fact_manifest",
        "rpc",
        "source_manifest_bytes",
        "source_docs",
        "rules",
        "arxml_resolver",
    }


def test_build_reference_input_package_rejects_schema_invalid_profile():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    del profile["profile_id"]
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_rejects_schema_invalid_rpc():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    del rpc["supported_layers"]
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_rejects_schema_invalid_fact_manifest():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    del fact_manifest["facts"]
    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_rejects_invariant_violating_profile_before_resolve_scope(
    monkeypatch,
):
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    # Schema-valid (no schema-level uniqueness constraint on use_case_id) but
    # invariant-violating: a duplicate use_case_id -- profile_invariants.check_invariants'
    # job, not sut-profile.schema.json's (per profile_invariants.py's docstring).
    profile = copy.deepcopy(profile)
    profile["use_cases"].append(copy.deepcopy(profile["use_cases"][0]))

    def _resolve_scope_should_not_be_reached(*args, **kwargs):
        raise AssertionError("resolve_scope must not be reached for an invariant-violating profile")

    monkeypatch.setattr(rib, "resolve_scope", _resolve_scope_should_not_be_reached)

    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_rejects_dangling_ref_profile_before_resolve_scope(
    monkeypatch,
):
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    # Schema-valid but invariant-violating: an operation claim's use_case_refs entry
    # that does not resolve to any declared use_case_id ("dangling-use-case-ref" --
    # profile_invariants.check_invariants' job, not sut-profile.schema.json's).
    profile = copy.deepcopy(profile)
    profile["layers"][0]["operations"][0]["use_case_refs"] = ["UC-DOES-NOT-EXIST"]

    def _resolve_scope_should_not_be_reached(*args, **kwargs):
        raise AssertionError("resolve_scope must not be reached for an invariant-violating profile")

    monkeypatch.setattr(rib, "resolve_scope", _resolve_scope_should_not_be_reached)

    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_rejects_non_conformant_rpc_manifest_pair(monkeypatch):
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    tampered_rpc = {**rpc, "reference_id": "mismatched-reference-id"}

    def _select_should_not_be_reached(*args, **kwargs):
        raise AssertionError("select_scoped_facts must not be reached when conformance fails")

    monkeypatch.setattr(rib, "select_scoped_facts", _select_should_not_be_reached)

    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=tampered_rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_materialization_not_reached_on_blocking_issues(monkeypatch):
    """A dependency-free `expected-output` fact is a Decision #6 blocking
    issue (`reference_selector.py`) once the selection is non-empty. The RPC
    still declares an `oracle_capabilities` entry covering it, so
    `manifest_conformance.check` (which requires oracle-capability coverage)
    passes -- the failure is purely `select_scoped_facts`'s `blocking_issues`,
    reached only after every earlier check passed."""
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    fact_manifest = copy.deepcopy(fact_manifest)
    fact_manifest["facts"].append(
        {
            "canonical_id": "requirements:requirement:REQ-1-oracle",
            "layer": "requirements",
            "fact_kind": "requirement",
            "fact_role": "expected-output",
            "source": {"path": "canonical/requirements.yaml", "selectors": ["/requirements/0"]},
            "content_digest": rib._canonical_json_digest([{"id": "REQ-1"}]),
            "selectable": False,
        }
    )
    fact_manifest_bytes = json.dumps(fact_manifest, sort_keys=True).encode("utf-8")
    fact_manifest_hash = "sha256:" + hashlib.sha256(fact_manifest_bytes).hexdigest()
    rpc = {
        **rpc,
        "oracle_capabilities": [
            {
                "capability_id": "cap-1",
                "description": "synthetic capability",
                "compares_fact_kinds": ["requirement"],
            }
        ],
        "fact_manifest_ref": {
            "path": "contract/fact-manifest.yaml",
            "content_hash": fact_manifest_hash,
        },
    }

    def _materialize_should_not_be_reached(*args, **kwargs):
        raise AssertionError("materialize_payload must not be reached when blocking_issues fire")

    monkeypatch.setattr(rib, "materialize_payload", _materialize_should_not_be_reached)

    with pytest.raises(rib.ReferenceInputBuildError):
        rib.build_reference_input_package(
            profile,
            fact_manifest=fact_manifest,
            rpc=rpc,
            source_manifest_bytes=fact_manifest_bytes,
            source_docs=source_docs,
            rules=rules,
        )


def test_build_reference_input_package_changing_rules_changes_the_manifest():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()

    manifest_with_selection, _ = rib.build_reference_input_package(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
    )

    unsupported_rules = _unsupported_rules_catalog()
    manifest_without_selection, payload_without_selection = rib.build_reference_input_package(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=unsupported_rules,
    )

    assert manifest_with_selection["selected_facts"] != []
    assert manifest_without_selection["selected_facts"] == []
    assert payload_without_selection["entries"] == []
    assert manifest_with_selection != manifest_without_selection
    assert (
        manifest_with_selection["selection_rules_ref"]
        != manifest_without_selection["selection_rules_ref"]
    )


def test_build_reference_input_package_payload_round_trips_through_yaml_to_the_same_hash():
    """Decision #4/#6: `payload_ref.content_hash` is the canonical-JSON
    digest of the payload *dict*, not of any artifact's raw bytes -- so a
    YAML round trip of the payload must still canonicalize to the same hash
    (the property the Task 4 fixture drift test exercises against a real
    committed `.payload.yaml`)."""
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    manifest, payload = rib.build_reference_input_package(
        profile,
        fact_manifest=fact_manifest,
        rpc=rpc,
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=source_docs,
        rules=rules,
    )
    round_tripped = yaml.safe_load(yaml.safe_dump(payload, sort_keys=True))
    assert rib._canonical_json_digest(round_tripped) == manifest["payload_ref"]["content_hash"]


def test_build_reference_input_package_is_byte_reproducible_across_two_runs():
    profile, fact_manifest, fact_manifest_bytes, rpc, rules, source_docs = _pipeline_scenario()
    first_manifest, first_payload = rib.build_reference_input_package(
        copy.deepcopy(profile),
        fact_manifest=copy.deepcopy(fact_manifest),
        rpc=copy.deepcopy(rpc),
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=copy.deepcopy(source_docs),
        rules=copy.deepcopy(rules),
    )
    second_manifest, second_payload = rib.build_reference_input_package(
        copy.deepcopy(profile),
        fact_manifest=copy.deepcopy(fact_manifest),
        rpc=copy.deepcopy(rpc),
        source_manifest_bytes=fact_manifest_bytes,
        source_docs=copy.deepcopy(source_docs),
        rules=copy.deepcopy(rules),
    )
    assert json.dumps(first_manifest, sort_keys=True) == json.dumps(second_manifest, sort_keys=True)
    assert json.dumps(first_payload, sort_keys=True) == json.dumps(second_payload, sort_keys=True)
