"""The synthetic reference, and the bundle of five inputs a run is pointed at, that
`test_cli_arxml_compare*.py` share."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from tools.assessment.arxml import loading
from tools.assessment.compare import comparison
from tools.assessment.tests import _compare_doubles
from tools.assessment.tests._compare_doubles import document_entry, write_yaml

#: The test case every fixture policy runs as, and the one every finding's `source_refs` cites.
TEST_CASE = "TC-ARCH-01"

#: A minimal AUTOSAR document holding one interface and one data type under `/Sut`, plus a vendor
#: package `/Vendor` holding one element the reader does not model. Four `unknown_entities`, of two
#: kinds, and the distinction is the point: the `/Sut` package and the data element `/Sut/Iface/Sig`
#: are the container and the content of matched entities, which the difference accounts for since
#: M3C-0, so they are unexpected under no policy; `/Vendor` and what it holds are under no matched
#: entity, reference nothing matched and are referenced by nothing matched, so they are what a
#: per-test policy acts on. A "clean" comparison is therefore one whose policy names *those* --
#: see :data:`UNKNOWN_KEYS` -- and until the calibration it was one that had to name every package
#: and data element as well.
DOCUMENT = """<?xml version="1.0" encoding="UTF-8"?>
<AUTOSAR xmlns="http://autosar.org/schema/r4.0">
  <AR-PACKAGES>
    <AR-PACKAGE>
      <SHORT-NAME>Sut</SHORT-NAME>
      <ELEMENTS>
        <SENDER-RECEIVER-INTERFACE>
          <SHORT-NAME>Iface</SHORT-NAME>
          <DATA-ELEMENTS>
            <VARIABLE-DATA-PROTOTYPE>
              <SHORT-NAME>Sig</SHORT-NAME>
              <TYPE-TREF DEST="APPLICATION-PRIMITIVE-DATA-TYPE">/Sut/Dt</TYPE-TREF>
            </VARIABLE-DATA-PROTOTYPE>
          </DATA-ELEMENTS>
        </SENDER-RECEIVER-INTERFACE>
        <APPLICATION-PRIMITIVE-DATA-TYPE>
          <SHORT-NAME>Dt</SHORT-NAME>
          <CATEGORY>VALUE</CATEGORY>
        </APPLICATION-PRIMITIVE-DATA-TYPE>
      </ELEMENTS>
    </AR-PACKAGE>
    <AR-PACKAGE>
      <SHORT-NAME>Vendor</SHORT-NAME>
      <ELEMENTS>
        <UNIT>
          <SHORT-NAME>VendorUnit</SHORT-NAME>
        </UNIT>
      </ELEMENTS>
    </AR-PACKAGE>
  </AR-PACKAGES>
</AUTOSAR>
"""

#: The same document with the interface renamed, so the fact bound to `/Sut/Iface` has no
#: counterpart and the candidate declares one entity nothing selected.
RENAMED_DOCUMENT = DOCUMENT.replace(
    "<SHORT-NAME>Iface</SHORT-NAME>", "<SHORT-NAME>Other</SHORT-NAME>"
)

#: The two facts the synthetic contract selects.
INTERFACE_FACT = "architecture:arxml-graph-entity:interface/authored/Iface"
DATA_TYPE_FACT = "architecture:arxml-graph-entity:data-type/authored/Dt"

#: The candidate keys that are `unknown_entities` in every one of these documents **and that
#: nothing matched accounts for**: the vendor package and the unmodelled element it holds. A
#: comparison whose policy does not name them reports each as unexpected. The documents' other two
#: `unknown_entities`, `/Sut` and `/Sut/Iface/Sig`, are deliberately not here: the one is the
#: container of the matched `/Sut/Dt`, the other the content of the matched `/Sut/Iface`, and the
#: difference accounts for both.
UNKNOWN_KEYS = ("/Vendor", "/Vendor/VendorUnit")


# --------------------------------------------------------------------------
# The synthetic reference, and the four inputs a run is pointed at.
# --------------------------------------------------------------------------


def _reference(root: Path) -> Path:
    """A whole reference -- one document, a manifest, a join configuration and a contract -- and the
    path to the contract, which is the only one of the four `compare` is pointed at.

    The scaffolding is `_compare_doubles.synthetic_reference`, shared with `_oracle_inputs.py`;
    the content is this suite's own two-entity world, which is what makes what these tests assert
    legible.
    """
    return _compare_doubles.synthetic_reference(
        root / "ref",
        reference_id="fixture",
        capability_id=comparison.CAPABILITY_ID,
        documents={"arch/authored.arxml": DOCUMENT},
        facts=[_compare_doubles.fact(INTERFACE_FACT), _compare_doubles.fact(DATA_TYPE_FACT)],
        collections={"interface": "interfaces", "data-type": "data_types"},
        sources={"authored": "arch/authored.arxml"},
        capability_description=(
            "Compares the candidate architecture graph against this reference's own re-derived "
            "projection."
        ),
    )


def _identity_map(path: Path, entries=None) -> Path:
    return write_yaml(
        path,
        {
            "schema_version": "1",
            "reference_id": "fixture",
            "reference_version": "1.0.0",
            "capability_id": comparison.CAPABILITY_ID,
            "entries": {INTERFACE_FACT: "/Sut/Iface", DATA_TYPE_FACT: "/Sut/Dt"}
            if entries is None
            else entries,
        },
    )


def _policy(path: Path, **overrides) -> Path:
    """The per-test policy: which test case this comparison is, and what an unselected entity means.

    `allow-listed` naming the two vendor `unknown_entities` is what a clean comparison needs here
    -- see :data:`UNKNOWN_KEYS`.
    """
    document = _compare_doubles.policy_document(
        capability_id=comparison.CAPABILITY_ID,
        test_case_id=TEST_CASE,
        allow_list=UNKNOWN_KEYS,
    )
    # Applied to the finished document, never folded into the arguments above: a `test_case_id`
    # override has to leave `test_cases` keyed by the *declared* id, which is exactly the shape that
    # makes "the run names a test case the policy does not declare" expressible.
    document.update(overrides)
    return write_yaml(path, document)


#: The instrument a record names. Not optional decoration: the record's own schema says a null
#: validator means no validator was ever built, and forces **every** document under it to be
#: `blocked` -- so a fixture that left it null could not express a `valid` document at all.
VALIDATOR = {"name": "xmlschema", "version": "4.2.0"}


def _record(path: Path, *, documents, validator=VALIDATOR) -> Path:
    return write_yaml(
        path,
        _compare_doubles.validation_record_document(documents=documents, validator=validator),
    )


@dataclasses.dataclass(frozen=True)
class Bundle:
    """The five paths one invocation names, plus the working directory they live in."""

    work: Path
    candidate: Path
    contract: Path
    identity_map: Path
    validation_record: Path
    policy: Path
    #: Not one of the five paths an invocation names -- `compare` finds it beside the contract. It
    #: travels on the bundle anyway because it is an input a comparison reads and can therefore be
    #: broken, which is the whole of what `BROKEN_INPUTS` in
    #: `test_cli_arxml_compare_exit_codes.py` needs.
    join: Path

    def argv(self, **overrides):
        parts = {
            "--candidate": self.candidate,
            "--contract": self.contract,
            "--identity-map": self.identity_map,
            "--validation-record": self.validation_record,
            "--policy": self.policy,
        }
        parts.update(overrides)
        return ["arxml", "compare"] + [
            token for option, value in parts.items() for token in (option, str(value))
        ]


def _bundle(root: Path, *, document=DOCUMENT, outcome="valid", reason=None, **policy) -> Bundle:
    """A whole runnable comparison in `root`, valid by default in every respect.

    Every negative case is this bundle with exactly one thing changed, which is what keeps a
    refusal test about the thing it names rather than about a fixture that was never runnable.
    """
    contract = _reference(root)
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    candidate = work / "candidate.arxml"
    candidate.write_text(document, encoding="utf-8")
    record_path = _record(
        work / "arxml-schema-validation.record.yaml",
        documents={
            "candidate.arxml": document_entry(
                loading.document_digest(candidate), outcome=outcome, reason=reason
            )
        },
        # `validator-unavailable` is a run-scoped block: no validator was ever built, and the
        # record's own schema forbids naming one that was not.
        validator=None if reason == "validator-unavailable" else VALIDATOR,
    )
    return Bundle(
        work=work,
        candidate=candidate,
        contract=contract,
        identity_map=_identity_map(work / "identity-map.yaml"),
        validation_record=record_path,
        policy=_policy(work / "policy.yaml", **policy),
        join=contract.parent / comparison.JOIN_FILE_NAME,
    )


@pytest.fixture
def bundle(tmp_path):
    return _bundle(tmp_path)
