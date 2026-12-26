"""The comparator is no longer vacuous on the remediated reference -- the CI-side half.

The operator-side half runs `xavet arxml compare` over the committed `Epb_ConfigI.arxml` and two
schema-validated mutants of it, and is recorded in `reference/epb/PROVENANCE.md` ("Remediation
(2026-08-23)"); it cannot run here because every mutant is different bytes needing its own
validation record against the licensed schema. This module is the same three cases over the
*projection*, which needs no schema: the reader's projection of the remediated document is compared
against the expected projection the contract selects, exactly as `compare` does it minus the record.

What "no longer vacuous" means, measured: before the remediation the derived file carried no
component types, no port prototypes and no standard connectors, so the expected side held no
endpoint and no direction to differ from a candidate's -- a wrong wiring compared clean. After it,
the derived document compared against itself produces **no** `missing-required-entity` for any fact
the derived document holds and **no** `field-mismatch` at all, and each of two one-line mutants
produces exactly one `field-mismatch`, on the entity and field that was mutated.

The eleven `missing-required-entity` findings the baseline *does* produce are the authored
document's own facts: `compare` takes exactly one candidate, the EPB contract selects facts from
two documents, and the CLI reference (§4.6) says neither EPB document alone comes out clean for that
reason. They are pinned here as exactly the `authored` facts so a missing *derived* fact cannot hide
among them.

Re-measured after the 2026-09-06 calibration, which absolutized every reference the derived document
carries: the three cases hold unchanged -- no `field-mismatch`, no `unmapped-reference-target`, the
eleven `authored` misses, one finding per mutant -- and two of them now hold for a stronger reason.
The empty `unmapped-reference-target` used to be the difference's silence: a `compu_method_key` of
`/Ag1` was untranslatable on **both** sides, so the field was never compared at all. Now every such
target is an absolute path the identity map binds on both sides, and the empty result is a
comparison that ran and agreed; the baseline asserts the binding so the silence cannot return
unnoticed. And the document that once needed fifty-six `reference-escaped` repairs to be read needs
none, so the baseline asserts no `candidate-repair` and no `dangling-reference` as well -- the
comparator's half of the calibration's exit condition.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tools.assessment.arxml import candidate as candidate_module
from tools.assessment.compare import (
    consistency,
    diff,
    identity,
    oracle,
)
from tools.assessment.compare import expected as expected_module
from tools.assessment.tests import _wheel_inventory
from tools.harness.source_files import DERIVED_SUBSET
from tools.harness.tests._built_files import built_file

REPO_ROOT = _wheel_inventory.REPO_ROOT
REFERENCE_ROOT = REPO_ROOT / "reference/epb"
CONTRACT_DIR = REFERENCE_ROOT / "contract"
DERIVED = REFERENCE_ROOT / "arch/Epb_ConfigI.arxml"
CAPABILITY = "architecture-graph-diff"

#: The fact each mutant is expected to be reported on, and the field the mutation touches.
SWAPPED_CONNECTOR = (
    "architecture:arxml-graph-entity:connector/extracted/"
    "BodyPitchAgAbsltEstimdOfSuspToBodyPitchAgAbsltEstimdOfEpb"
)
FLIPPED_PORT = "architecture:arxml-graph-entity:port/extracted/Epb/EpbActrFltSt"

#: The two one-line mutations, as (old, new) text replacements over the committed bytes. The
#: swapped endpoint points the first assembly connector's requester at another existing R-port of
#: the same component; the flipped port turns Epb's P-port into an R-port (tag and interface
#: reference element renamed, the interface value unchanged). Both stay schema-valid, which the
#: operator-side run established against the licensed schema.
SWAP_OLD = (
    '<TARGET-R-PORT-REF DEST="R-PORT-PROTOTYPE">'
    "/Epb_ConfigI/SwComponentTypes/Epb/BodyPitchAgAbsltEstimd</TARGET-R-PORT-REF>"
)
SWAP_NEW = SWAP_OLD.replace("Epb/BodyPitchAgAbsltEstimd", "Epb/PrkgBrkAppldIndcn")
FLIP_BLOCK = re.compile(
    r"<P-PORT-PROTOTYPE>\s*<SHORT-NAME>EpbActrFltSt</SHORT-NAME>.*?</P-PORT-PROTOTYPE>",
    re.DOTALL,
)


def _policy() -> oracle.ComparisonPolicy:
    return oracle.ComparisonPolicy(
        test_case_id="TC-ARCH-01", unexpected_entity_policy=oracle.POLICY_REPORT_ONLY
    )


@pytest.fixture(scope="module")
def expected():
    built_file(DERIVED_SUBSET)
    join = expected_module.read_join_configuration(
        CONTRACT_DIR / "architecture-join.yaml", capability_id=CAPABILITY
    )
    manifest = yaml.safe_load((CONTRACT_DIR / "fact-manifest.yaml").read_text(encoding="utf-8"))
    return expected_module.derive_expected_projection(
        join=join, manifest=manifest, reference_root=REFERENCE_ROOT
    )


@pytest.fixture(scope="module")
def identity_map():
    return identity.read_identity_map(
        CONTRACT_DIR / "architecture-identity-map.yaml", capability_id=CAPABILITY
    )


@pytest.fixture(scope="module")
def derived_text():
    built_file(DERIVED_SUBSET)
    return DERIVED.read_text(encoding="utf-8")


def _findings(expected, identity_map, candidate_path: Path):
    candidate = candidate_module.read_projection(candidate_path)
    difference = diff.compute_difference(
        expected=expected, candidate=candidate, identity_map=identity_map
    )
    checked = consistency.check_candidate(candidate, identity_map=identity_map)
    return oracle.produce_findings(
        difference=difference,
        consistency=checked,
        candidate=candidate,
        unmapped_canonical_ids=(),
        validation=None,
        policy=_policy(),
    )


def _of_kind(drafts, kind):
    return [d for d in drafts if d.kind == kind]


def _canonical_id(draft) -> str:
    """The fact a missing/mismatch finding is about: the description opens with its canonical id."""
    return draft.draft.description.split(": ", 1)[0]


def _mutant(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "Epb_ConfigI.arxml"
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# Case 1: the remediated document against itself.
# --------------------------------------------------------------------------


def test_the_remediated_derived_document_compares_clean_on_every_fact_it_holds(
    expected, identity_map
):
    drafts = _findings(expected, identity_map, DERIVED)

    assert _of_kind(drafts, oracle.KIND_FIELD_MISMATCH) == []
    assert _of_kind(drafts, oracle.KIND_UNMAPPED_REFERENCE_TARGET) == []
    assert _of_kind(drafts, oracle.KIND_DUPLICATE_DECLARATION) == []
    assert _of_kind(drafts, oracle.KIND_IDENTITY_COLLISION) == []
    # Since the 2026-09-06 calibration: read without a single repair, and every reference resolves.
    assert _of_kind(drafts, oracle.KIND_CANDIDATE_REPAIR) == []
    assert _of_kind(drafts, oracle.KIND_DANGLING_REFERENCE) == []

    missing = sorted(
        _canonical_id(d) for d in _of_kind(drafts, oracle.KIND_MISSING_REQUIRED_ENTITY)
    )
    # Exactly the other document's facts, and nothing the derived document holds.
    assert missing, "a vacuous comparison would miss nothing because it expected nothing"
    assert all("/authored/" in canonical_id for canonical_id in missing), missing
    authored = sorted(
        canonical_id for canonical_id in expected.entities if "/authored/" in canonical_id
    )
    assert missing == authored


def test_the_baseline_is_not_vacuous_on_reference_targets(expected):
    """Why the empty `unmapped-reference-target` above is a result rather than an absence.

    Before the calibration the expected side's `compu_method_key`s and data-element `type_key`s
    were `/Ag1`-style keys no document defined, untranslatable on both sides, and the difference
    drops such a field in silence (`consistency`'s docstring says exactly this). An empty finding
    list then said nothing about the reference chain. Since the calibration every one of them is a
    key the projection itself holds -- bound by the identity map, compared on both sides -- so the
    empty list means the twelve compu-method and sixteen type references were compared and agreed.
    Pinned as *all* mapped and at their measured counts, so a target drifting back to an unbound
    spelling fails here rather than being dropped quietly by the difference again. The twelve
    `unit_key`s are deliberately not in this set: the reader models no `units` collection, so they
    resolve into `unknown_entities`, which `consistency` accepts and no fact binds.
    """
    expected_keys = set(expected.expected_keys)
    compu_method_targets = [
        entity.record["compu_method_key"]
        for entity in expected.entities.values()
        if entity.collection == "data_types"
    ]
    type_targets = [
        element["type_key"]
        for entity in expected.entities.values()
        if entity.collection == "interfaces"
        for element in entity.record["data_elements"]
    ]

    assert len(compu_method_targets) == 12
    assert len(type_targets) == 16
    assert all(target in expected_keys for target in compu_method_targets + type_targets)


def test_the_baseline_is_not_vacuous_on_endpoints_or_directions(expected):
    """The expected side carries what the mutants below differ in."""
    connector = expected.entities[SWAPPED_CONNECTOR].record
    assert len(connector["endpoints"]) == 2
    assert all(endpoint["component_key"] for endpoint in connector["endpoints"])
    assert expected.entities[FLIPPED_PORT].record["direction"] == "P"


# --------------------------------------------------------------------------
# Cases 2 and 3: one mutant each.
# --------------------------------------------------------------------------


def test_a_swapped_connector_endpoint_is_reported_on_that_connector(
    expected, identity_map, derived_text, tmp_path
):
    assert derived_text.count(SWAP_OLD) == 1
    path = _mutant(tmp_path, derived_text.replace(SWAP_OLD, SWAP_NEW))

    drafts = _findings(expected, identity_map, path)
    mismatches = _of_kind(drafts, oracle.KIND_FIELD_MISMATCH)

    assert [_canonical_id(d) for d in mismatches] == [SWAPPED_CONNECTOR]
    assert "`endpoints`" in mismatches[0].draft.description
    assert _of_kind(drafts, oracle.KIND_MISSING_REQUIRED_ENTITY) == _of_kind(
        _findings(expected, identity_map, DERIVED), oracle.KIND_MISSING_REQUIRED_ENTITY
    )


def test_a_port_turned_from_p_to_r_is_reported_on_that_port(
    expected, identity_map, derived_text, tmp_path
):
    block = FLIP_BLOCK.search(derived_text)
    assert block is not None
    flipped = (
        block.group(0)
        .replace("<P-PORT-PROTOTYPE>", "<R-PORT-PROTOTYPE>")
        .replace("</P-PORT-PROTOTYPE>", "</R-PORT-PROTOTYPE>")
        .replace("PROVIDED-INTERFACE-TREF", "REQUIRED-INTERFACE-TREF")
    )
    path = _mutant(tmp_path, derived_text[: block.start()] + flipped + derived_text[block.end() :])

    drafts = _findings(expected, identity_map, path)
    mismatches = _of_kind(drafts, oracle.KIND_FIELD_MISMATCH)

    assert [_canonical_id(d) for d in mismatches] == [FLIPPED_PORT]
    assert "`direction`" in mismatches[0].draft.description
    assert "expected 'P', candidate 'R'" in mismatches[0].draft.description
