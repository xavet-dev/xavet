"""M3C-0's central invariant -- the contract chain did not move -- asserted against the committed
bytes rather than argued.

The calibration changed the two TRUSTED reference documents: every reference the derived subset and
the authored file carry became an absolute AUTOSAR path with no `BASE` attribute, and the derived
subset gained a `Units` package. The harness reader was made indifferent to the spelling *first*
(Task 1: every reference field reads to its last segment), so that `expected_arxml_graph.yaml`,
`fact-manifest.yaml`, `reference-project-contract.yaml`, `architecture-identity-map.yaml` and the
twelve `reference-input` / `assessment-plan` fixtures that pin the manifest's digest would stay
byte-identical -- the calibration changes the documents, not the chain every assessment is made
against.

That is an argument, and this module is where it stops being one. The existing drift tests
(`tools/harness/tests/test_epb_manifest_builder.py`, `tools/harness/tests/test_expected.py`,
`test_assessment_package_builder_epb.py`, `test_reference_input_builder.py`,
`test_reference_project_contract.py`) show that the committed chain equals what the builders derive
from the calibrated documents today. What they cannot show is that the chain equals what it was
**before** the plan, because a regeneration moves those pins together with the files and every one
of them would go green again. So the digests everything downstream cites are pinned here to the
values they had on 2026-09-05, as literals: the raw sha256 of `contract/fact-manifest.yaml` and the
RPC's `fact_manifest_ref.content_hash`, and beside them the raw sha256 of the identity map (which
nothing derives, so no drift test would notice it moving), the contract file and the expected
graph. Nothing here is derived from the current files. The moment any literal has to change, the
chain moved, and that is a decision to state openly, never a regeneration.

The third test is the non-vacuity: the two pins above would also hold on a checkout where the
calibration never happened, so it asserts, over the same two documents, that the calibration did --
no `BASE` attribute anywhere, and the `Units` package present. The chain is byte-identical
*although* the documents changed, which is the whole claim.

**The chain moved once since, on purpose.** The rename of 2026-12-19 (the authored component `Epb`
became `EpbCtrl`; reference/epb/PROVENANCE.md "Rename (2026-12-19)") changed canonical ids, so it
regenerated the chain as contract 4.0.0 by plan and owner decision. The literals now pin the chain
that rename left; the calibration's own claim -- that *it* did not move the chain -- held until then
and is in this file's history. A later move is again a plan's decision, stated there, never a
regeneration that makes these go green.
"""

from __future__ import annotations

import hashlib

import pytest
import yaml

from tools.assessment.arxml import candidate as candidate_module
from tools.assessment.compare import consistency
from tools.assessment.tests import _wheel_inventory
from tools.harness.tests._built_files import needs_derived_subset

REPO_ROOT = _wheel_inventory.REPO_ROOT
CONTRACT_DIR = REPO_ROOT / "reference/epb/contract"
MANIFEST_PATH = CONTRACT_DIR / "fact-manifest.yaml"
CONTRACT_PATH = CONTRACT_DIR / "reference-project-contract.yaml"
DERIVED_PATH = REPO_ROOT / "reference/epb/arch/Epb_ConfigI.arxml"
AUTHORED_PATH = REPO_ROOT / "reference/epb/arch/Epb_ConfigI_authored.arxml"

#: sha256 of `reference/epb/contract/fact-manifest.yaml`'s raw bytes as committed before this plan
#: (`git show 3768be6:reference/epb/contract/fact-manifest.yaml | shasum -a 256`, the merge of
#: M3A-2b, the last commit on `main` before Task 1). The RPC's `fact_manifest_ref.content_hash` is
#: the same digest `sha256:`-prefixed, because that field is defined as the raw-byte digest of the
#: manifest and `test_reference_project_contract.py` keeps the two in step -- so one literal, stated
#: once, and the second test asserts the contract still says it.
#: Moved by the rename of 2026-12-19 from `e078416b…c2d6`, the pre-calibration value.
PINNED_MANIFEST_SHA256 = "d4712a5759a77217934b16152f6687f3084d30c64f95ec0f339812df8638d9aa"

#: The other three chain members the module docstring names, pinned the same way (`git show
#: 3768be6:<path> | shasum -a 256`, and for the two contract files the digests `PROVENANCE.md`'s
#: 2026-08-23 compare table already records). The identity map is hand-authored and nothing derives
#: it, so no drift test would notice it moving; the contract file is what cites the manifest; the
#: expected graph is what the manifest is built from. A regeneration would move the drift tests'
#: expectations together with these files, which is exactly why they are literals here.
#: Moved by the rename of 2026-12-19 from `e310a205…`, `e7378ead…` and `0b574ad0…` respectively.
PINNED_CHAIN_SHA256 = {
    CONTRACT_DIR / "architecture-identity-map.yaml": (
        "c3957bc48a121b7b61489686fe052a11de12a535d0de09ba27b0d5f16a3455b5"
    ),
    CONTRACT_PATH: "2f7545741e230bed0af900cde0f866754b225dae17d137926c652396038d035e",
    REPO_ROOT / "reference/epb/expected/expected_arxml_graph.yaml": (
        "02294ea88cfcec4661b72b8d3cd6d70a7d56c566bacf8600dbb85d3c2f342be4"
    ),
}


def test_the_fact_manifests_bytes_are_the_pinned_ones():
    """The raw bytes, not a parsed-and-re-serialized form: the RPC's `content_hash` is a digest of
    the file, the assessment-plan and reference-input fixtures pin that digest, and a manifest that
    re-serializes to the same YAML but differs in a byte would move every one of them."""
    digest = hashlib.sha256(MANIFEST_PATH.read_bytes()).hexdigest()

    assert digest == PINNED_MANIFEST_SHA256


@pytest.mark.parametrize("path", sorted(PINNED_CHAIN_SHA256), ids=lambda path: path.name)
def test_the_identity_map_the_contract_and_the_expected_graph_are_the_pinned_ones(path):
    """The rest of the chain, as literals: the drift tests would go green again after a
    regeneration, and the identity map has no drift test at all."""
    assert hashlib.sha256(path.read_bytes()).hexdigest() == PINNED_CHAIN_SHA256[path]


def test_the_contract_cites_the_pinned_manifest():
    """Read from the committed RPC and compared to the literal -- not re-derived from the manifest,
    which is what `test_reference_project_contract.py`'s drift check does and what would go green
    after a regeneration too."""
    contract = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
    reference = contract["fact_manifest_ref"]

    assert reference["path"] == "contract/fact-manifest.yaml"
    assert reference["content_hash"] == "sha256:" + PINNED_MANIFEST_SHA256


@needs_derived_subset
def test_the_invariant_is_asserted_over_the_calibrated_documents():
    """Non-vacuity for the two pins above, which a pre-calibration checkout would also satisfy.

    The structural pins on the calibrated bytes -- every reference absolute, exactly four units --
    live with the extractor in `tools/harness/tests/test_source.py`; this asserts only the two marks
    the calibration left that the chain had to survive: the `BASE` attribute is gone from both
    documents (8 in the authored file and 51 in the derived one before Tasks 3 and 4, measured on
    the pre-plan bytes with `git show 3768be6:<path> | grep -c ' BASE="'`), and the derived file
    carries the `Units` package that is the reference's only new package.
    """
    derived = DERIVED_PATH.read_text(encoding="utf-8")
    authored = AUTHORED_PATH.read_text(encoding="utf-8")

    assert ' BASE="' not in derived
    assert ' BASE="' not in authored
    assert derived.count("<SHORT-NAME>Units</SHORT-NAME>") == 1


def test_the_authored_document_alone_dangles_on_exactly_its_two_unit_references():
    """The residue the calibration leaves, pinned: read alone, the authored file's two
    cross-document `UNIT-REF`s (`/Epb_ConfigI/Units/NoUnit`, resolving into the derived subset)
    are its only `dangling-reference`s, from its two data types' `unit_key`, and nothing else in
    it dangles or is ambiguous. `docs/assessor-workbench-cli.md` §4.6 states the count; this is
    where it is measured."""
    projection = candidate_module.read_projection(AUTHORED_PATH)
    issues = consistency.check_candidate(projection).references

    assert projection["defects"] == []
    assert [
        (issue.collection, issue.field, issue.target_key, issue.reason) for issue in issues
    ] == [
        (
            "data_types",
            "unit_key",
            "/Epb_ConfigI/Units/NoUnit",
            consistency.REASON_DANGLING_REFERENCE,
        ),
        (
            "data_types",
            "unit_key",
            "/Epb_ConfigI/Units/NoUnit",
            consistency.REASON_DANGLING_REFERENCE,
        ),
    ]
    assert len({issue.candidate_key for issue in issues}) == 2
