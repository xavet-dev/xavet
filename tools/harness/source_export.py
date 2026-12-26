"""The known-good EPB export, assembled from the text of the two reference documents.

The export is the golden reference as one document: the top-level ``AR-PACKAGE`` subtrees of the
derived subset and of the authored file under one ``<AUTOSAR>`` root, byte for byte, with a head of
its own and without the ``PortPrototypeBlueprints`` package.
``tools/assessment/tests/_epb_candidate.py`` says why the tests need this document and why it is
made this way.

The header and the provenance text name ``_epb_candidate.py:build_known_good_export`` as the
generator. The text is part of the pinned bytes, so it stays; that function calls this module.

``python -m tools.harness.source --build`` writes the result. Like ``source_facts`` and
``source_emit``, this module never imports ``source``: that one runs as ``__main__``, and importing it
would load a second copy.
"""

from __future__ import annotations

import hashlib

from tools.harness.source_files import DERIVED_SUBSET

#: The two TRUSTED reference documents, relative to the root of the repository, in the order their
#: packages are assembled: the derived subset first (it is the one the authored file's
#: cross-document `UNIT-REF`s resolve into), the authored file second.
DERIVED_PATH = DERIVED_SUBSET.path
AUTHORED_PATH = "reference/epb/arch/Epb_ConfigI_authored.arxml"

#: The one package the export drops, and how many blueprints the cut is required to remove.
DROPPED_PACKAGE = "PortPrototypeBlueprints"
DROPPED_BLUEPRINT_COUNT = 14

#: The date the fixture and its record were generated. A literal rather than the clock, so that the
#: generator is a pure function of the reference bytes and the drift test can hold. First
#: 2026-09-06 (M3C-0); 2026-12-19 after the rename of the authored component to `EpbCtrl`
#: (reference/epb/PROVENANCE.md, "Rename (2026-12-19)").
GENERATED_ON = "2026-12-19"
SCHEMA_RELEASE = "AUTOSAR R22-11"

#: The root `<AR-PACKAGES>` of a reference document, by its exact indentation. Nested `AR-PACKAGES`
#: sit at six spaces or deeper, so these two markers each occur exactly once in either document.
_PACKAGES_OPEN = "\n  <AR-PACKAGES>\n"
_PACKAGES_CLOSE = "\n  </AR-PACKAGES>\n"
#: The dropped package's opener at the depth the derived subset writes its packages, and the closer
#: of any package at that depth.
_DROPPED_OPEN = f"        <AR-PACKAGE>\n          <SHORT-NAME>{DROPPED_PACKAGE}</SHORT-NAME>\n"
_PACKAGE_CLOSE = "        </AR-PACKAGE>\n"
_BLUEPRINT_TAG = "<PORT-PROTOTYPE-BLUEPRINT>"


def _root_packages(text: str, label: str) -> str:
    """The text between a reference document's root `<AR-PACKAGES>` and `</AR-PACKAGES>`, which is
    its one top-level `AR-PACKAGE` subtree, indentation and all."""
    if text.count(_PACKAGES_OPEN) != 1 or text.count(_PACKAGES_CLOSE) != 1:
        raise ValueError(f"{label}: expected exactly one root AR-PACKAGES element")
    start = text.index(_PACKAGES_OPEN) + len(_PACKAGES_OPEN)
    end = text.index(_PACKAGES_CLOSE) + 1  # keep the newline that ends the last package line
    return text[start:end]


def _drop_blueprint_package(packages: str) -> str:
    """`packages` without the `PortPrototypeBlueprints` package, by a text-level cut from its
    opener to the next package closer at the same depth.

    Asserted, not trusted: the cut holds exactly `DROPPED_BLUEPRINT_COUNT` blueprints and one
    package and the remainder holds none, so a reference that moved the package, nested another
    inside it or grew a fifteenth blueprint fails here rather than shipping a fixture that dropped
    the wrong thing.
    """
    if packages.count(_DROPPED_OPEN) != 1:
        raise ValueError(f"expected exactly one {DROPPED_PACKAGE} package")
    start = packages.index(_DROPPED_OPEN)
    end = packages.index(_PACKAGE_CLOSE, start) + len(_PACKAGE_CLOSE)
    cut, kept = packages[start:end], packages[:start] + packages[end:]
    if cut.count(_BLUEPRINT_TAG) != DROPPED_BLUEPRINT_COUNT:
        raise ValueError(
            f"the cut removes {cut.count(_BLUEPRINT_TAG)} blueprints, not {DROPPED_BLUEPRINT_COUNT}"
        )
    if cut.count("<AR-PACKAGE>") != 1 or kept.count(_BLUEPRINT_TAG) != 0:
        raise ValueError("the cut removed more, or left more, than the blueprint package")
    return kept


def _header_comment(digests: dict[str, str]) -> str:
    """The export's header comment. No `--` anywhere inside it: XML forbids a double hyphen in a
    comment, and the seeded headers avoid it for the same reason."""
    sources = "\n".join(f"    {path}  sha256 {digest}" for path, digest in digests.items())
    return f"""<!--
  XAVET project-authored known-good EPB export fixture (M3C-0 task 8). Generated, never edited by
  hand: `tools/assessment/tests/_epb_candidate.py:build_known_good_export` assembles it from the
  two TRUSTED reference documents named below, and `test_epb_candidate.py` asserts the committed
  bytes are its output. Not an AUTOSAR artifact: the reference bytes it carries are the project's
  own derived subset of, and authored addition to, the public {SCHEMA_RELEASE} AI specification
  (see reference/epb/PROVENANCE.md for their provenance and licensing), each of them validated
  against the official {SCHEMA_RELEASE} schema on the operator's machine before it was committed.

  The reference, exported as one document: the two documents' AR-PACKAGE subtrees, byte for byte,
  under one AUTOSAR root, minus the derived subset's PortPrototypeBlueprints package (fourteen
  upstream PORT-PROTOTYPE-BLUEPRINTs no fact names and no export built from the input package
  would carry). This is what a correct SUT export of the EPB Config I reference model holds, and
  it is the candidate the calibration plan's exit condition and M3C's acceptance are measured on:
  under the `architecture-only` plan's own policy (`forbid`, no allow-list) it compares to exactly
  one finding, the schema verdict CI cannot obtain.

  Sources, generated on {GENERATED_ON}:
{sources}

  The root ADMIN-DATA below is this document's own; it names the two source documents' provenance
  SDGs it stands in for. Every element-level ADMIN-DATA inside the packages is the reference's.
-->
"""


def _provenance(digests: dict[str, str]) -> str:
    """The root `ADMIN-DATA` of the export: one provenance `SDG` in the two sources' own `GID`,
    naming the two `SDG`s it replaces, so a reader of the export alone can find each package's
    provenance where it is recorded."""
    # The plan path below is frozen at its pre-move spelling: it is baked into the committed
    # fixture's bytes and its record's digest, and moving a citation is not a reason to regenerate a
    # TRUSTED-derived fixture. The rename of 2026-12-19 regenerated the fixture for its sources and
    # kept the spelling.
    text = (
        "KNOWN-GOOD EXPORT -- the EPB Config I golden reference assembled as one document, by "
        "tools/assessment/tests/_epb_candidate.py:build_known_good_export on "
        f"{GENERATED_ON} (docs/plans/20260906-m3c0-oracle-calibration-on-the-reference.md, "
        "Task 8). This ADMIN-DATA stands in for the root provenance SDGs (GID XAVET-DERIVATION, "
        "SD provenance) of the two documents whose AR-PACKAGE subtrees follow, verbatim: "
        f"{DERIVED_PATH} (DERIVED SUBSET, sha256 {digests[DERIVED_PATH]}), whose Epb_ConfigI package "
        f"is carried without its {DROPPED_PACKAGE} package, and {AUTHORED_PATH} (AUTHORED, sha256 "
        f"{digests[AUTHORED_PATH]}), whose Epb_ConfigI_Authored package is carried whole. What "
        "each element is, where it came from and under what licence is stated in those two "
        "documents and in reference/epb/PROVENANCE.md, not here; this document adds no element "
        "of its own and is the candidate the reference's own comparator is calibrated on."
    )
    return (
        "  <ADMIN-DATA>\n"
        "    <SDGS>\n"
        '      <SDG GID="XAVET-DERIVATION">\n'
        f'        <SD GID="provenance">{text}</SD>\n'
        "      </SDG>\n"
        "    </SDGS>\n"
        "  </ADMIN-DATA>\n"
    )


def build_known_good_export(derived: bytes, authored: bytes) -> bytes:
    """The known-good export of the two reference documents with these bytes.

    Deterministic in those bytes alone: the digests it prints are theirs, the date is a literal,
    and nothing is read from the clock or the environment. Raises ``ValueError`` when a document
    does not have the shape that the assembly relies on.
    """
    digests = {
        DERIVED_PATH: hashlib.sha256(derived).hexdigest(),
        AUTHORED_PATH: hashlib.sha256(authored).hexdigest(),
    }
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + _header_comment(digests)
        + '<AUTOSAR xmlns="http://autosar.org/schema/r4.0">\n'
        + _provenance(digests)
        + "  <AR-PACKAGES>\n"
        + _drop_blueprint_package(_root_packages(derived.decode("utf-8"), "derived"))
        + _root_packages(authored.decode("utf-8"), "authored")
        + "  </AR-PACKAGES>\n"
        + "</AUTOSAR>\n"
    )
    return document.encode("utf-8")
