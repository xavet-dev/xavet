"""Preflight: source, extract & verify the upstream AUTOSAR ARXML.

This module and its helpers are the *only* place that talks to the raw
upstream AUTOSAR CP R22-11 ``AUTOSAR_MOD_AISpecification`` package:

* :mod:`tools.harness.source_facts` holds what is read from upstream: the file
  names, the XML helpers, the port, unit and connector facts, and the derived
  ports with their directions. The table ``_DECLARED_DIRECTION`` and the
  function ``_corroborate_directions`` are there; ``PROVENANCE.md`` still
  places both in this file, where they were when it was written.
* :mod:`tools.harness.source_emit` holds what is written: the packages of the
  derived subset (``build_subset_tree``).
* :mod:`tools.harness.source_export` assembles the known-good export from the
  derived subset and the authored document.
* :mod:`tools.harness.source_files` names the two files that ``--build``
  writes, their digests, and the official address of the archive.

This module joins them (``extract_subset``), holds the checks and the command
line, and describes the algorithm of both halves below. It has four
independent modes:

* **default / offline** (clean-checkout-safe, no upstream archive needed):
  verify the committed derived subset ``reference/epb/arch/Epb_ConfigI.arxml``
  against the SHA-256 recorded in ``reference/epb/PROVENANCE.md``.
* **``--verify-upstream <archive>``**: given a path to the upstream
  ``AUTOSAR_MOD_AISpecification.zip``, deterministically reproduce the
  extraction and confirm the result is byte-identical to the committed
  derived subset.
* **``--regenerate <archive> --out <path>``**: run the same extraction and
  write its result -- the one way to change the derived subset, which is
  never edited by hand. The verify mode is how a regeneration is then shown
  to be what the archive reproduces.
* **``--build <archive>``**: for a copy of the repository without the files
  made from AUTOSAR material. Write both, the derived subset and the
  known-good export, to their places in this checkout. The archive and both
  results must have the pinned digests, and a file that is there with other
  content is never replaced. Nothing is downloaded.

Extraction algorithm (mechanical, not hand-typed from prose)
--------------------------------------------------------------
The public AI-Specification package does **not** contain a concrete `Epb`
component-type definition with instantiated ports/connectors (those live in
a private, non-distributed ``SwComponentTypes_Example`` package that upstream
only *references by name*). What upstream *does* contain, and what
``source_facts`` actually parses, is:

1. ``*_PortPrototypeBlueprint_Blueprint.arxml`` — named, reusable
   ``PORT-PROTOTYPE-BLUEPRINT`` elements (no P/R direction — direction is a
   property of how a component *uses* a blueprint, not of the blueprint
   itself).
2. ``*_Collection_Chassis_Blueprint.arxml`` — a domain "collection" of
   ``ELEMENT-REF`` pointers. Three things are mined from it:
   a. the component-type short names the collection references
      (``DEST`` = ``COMPOSITION-``/``ATOMIC-SW-COMPONENT-TYPE``): the
      dictionary that disambiguates ``Of<Component>`` boundaries in connector
      names, and -- the composition names alone -- the candidates from which
      the EPB composition is chosen (``_epb_composition``: the one
      composition whose short name prefixes every EPB connector reference,
      ``<composition>/<connector>``; zero or several is a ``ValueError``);
   b. ``ASSEMBLY-SW-CONNECTOR`` / ``DELEGATION-SW-CONNECTOR`` reference
      *names*, which upstream encodes as
      ``<port>Of<component>To<port>Of<component>`` (assembly) or
      ``<outerPort>To<innerPort>Of<component>`` (delegation) text strings.
      Parsing these names mechanically is the *only* way to discover which
      ports are actually wired to the `Epb` component in the shown example
      composition, and (for assembly connectors) which side is the
      provider (P) and which is the requester (R);
   c. the ``<component>/<port>`` references with ``DEST`` =
      ``P-PORT-PROTOTYPE``/``R-PORT-PROTOTYPE`` -- upstream's own statement
      of each named port's direction, against which every derived port
      prototype is cross-checked (``_corroborate_directions``; a
      disagreement or an absent reference is a ``ValueError``).
3. ``*_PortInterface_Blueprint.arxml`` — interface -> data element -> type.
4. ``*_ApplicationDataType_Blueprint.arxml`` — type -> compu-method ref.
5. ``*_CompuMethod_Blueprint.arxml`` — compu-method -> enum literals
   (``CATEGORY == TEXTTABLE``) or continuous/physical scaling
   (``CATEGORY == LINEAR`` etc., no discrete literals).
6. ``*_Unit_Standard.arxml`` — the ``UNIT`` elements (30, in upstream's one
   ``Units_obsolete`` package) that the ``UNIT-REF``s of steps 4 and 5 name.
   Exactly the referenced units are carried, as ``/Epb_ConfigI/Units/<name>``,
   in the order they are first referenced (see "Calibration" below); a
   referenced unit the file does not define is refused (a ``ValueError``,
   as every refusal in ``source_facts`` is).

A port is included in the derived Epb subset only if connector evidence (2b)
ties it to the `Epb` component; a blueprint whose short name merely follows
the `Epb*` / `*ToEpb` naming convention is not admitted on its name. This is
a strictly smaller set than the
19-required-port list in ``docs/reference-epb-interfaces.md`` (that list
mixes in ports only used for ESC-coupled / dynamic-apply configurations,
which the doc's own scope note already flags as possibly out of scope for
Config I) -- see PROVENANCE.md for the full accounting.

Derived SwComponentTypes package
--------------------------------
Upstream names the ``Epb``, ``Ssm`` and ``Susp`` component types, their
ports and the ``Chassis`` composition only as ``ELEMENT-REF`` text into a
non-public package, so the ``SwComponentTypes`` package of the derived
subset is a project derivation by five rules (PROVENANCE.md, "Derivation
table"): (1) an ``Epb`` port prototype's direction and interface come from
the ``PortFact`` (blueprint interface; direction from assembly-connector
evidence or, for the three delegation-only ports, from ``_DECLARED_DIRECTION``);
(2) a peer port on ``Ssm``/``Susp`` takes the connector text's name, the
``Epb`` port's interface and the opposite direction; (3) a delegation
connector's outer port on the composition takes the inner ``Epb`` port's
name, interface and direction; (4) ``Epb``/``Ssm``/``Susp`` are emitted as
``COMPOSITION-SW-COMPONENT-TYPE`` with ``PORTS`` only, the ``DEST`` upstream
gives them; (5) the composition is the one prefixing every connector
reference (2a above). Every direction rules 1-3 produce is cross-checked
against upstream's port ``DEST`` (2c above). Every derived element carries a
``DESC`` saying it is derived, and every derived port prototype carries an
``ADMIN-DATA/SDGS/SDG[@GID=DERIVATION_SDG_GID]`` (``"XAVET-DERIVATION"``)
with an ``SD[@GID=DIRECTION_SOURCE_SD_GID]`` (``"direction-source"``) whose
value is one of ``ASSEMBLY_DIRECTION_SOURCE`` / ``DECLARED_DIRECTION_SOURCE``
(rule 1), ``PEER_DIRECTION_SOURCE`` (rule 2) or ``OUTER_DIRECTION_SOURCE``
(rule 3); the reader (:mod:`tools.harness.arxml`) defaults an authored port
without the SDG to ``authored-component-port``. The file-level provenance
note is an ``SD[@GID="provenance"]`` of the same SDG on the root.

Calibration (2026-09-06): absolute references and the ``Units`` package
------------------------------------------------------------------------
Two rules, recorded here and in PROVENANCE.md's "Calibration (2026-09-06)"
section, decided when the M3B-2a comparator measured the reference as a
candidate of its own contract and found its references dangling:

* **Every reference the derived subset writes is an absolute AUTOSAR path
  with no ``BASE`` attribute**: ``/Epb_ConfigI/PortInterfaces/<name>``,
  ``/Epb_ConfigI/ApplicationDataTypes/<name>``,
  ``/Epb_ConfigI/CompuMethods/<name>``, ``/Epb_ConfigI/Units/<name>``, as
  the derived ``SwComponentTypes`` package already wrote its own. Until the
  calibration the five verbatim-package emitters (``INTERFACE-REF``,
  ``TYPE-TREF``, ``COMPU-METHOD-REF`` and the two ``UNIT-REF``s) copied
  upstream's bare short names under a ``BASE`` the document never declared
  (``REFERENCE-BASES``), so they were schema-valid and semantically dangling;
  the seeded synthetic family and this module's own stated intent were the
  absolute shape all along.
* **A ``Units`` package is derived from the sixth upstream file**,
  ``*_Unit_Standard.arxml``: exactly the ``UNIT``s the carried ``UNIT-REF``s
  name, in the order they are first referenced, each carrying its
  ``SHORT-NAME``, ``DISPLAY-NAME`` and ``FACTOR-SI-TO-UNIT`` verbatim.
  Upstream's ``LONG-NAME`` and ``DESC`` are dropped as documentation the
  subset does not carry, and its ``PHYSICAL-DIMENSION-REF`` (itself
  ``BASE``-relative into a package not carried) is dropped because its
  target is not carried; none of the carried units defines
  ``OFFSET-SI-TO-UNIT``, so none is written. Every child of ``UNIT`` is
  optional in R22-11. Absolutizing the ``UNIT-REF``s without carrying their
  targets would have turned a visibly relative reference into a confident
  absolute path to nothing.

Neither rule moves the contract chain: the harness reader
(:mod:`tools.harness.arxml`) reduces every reference to its last segment, so
the expected graph and the fact manifest read the same from either spelling.

Runnables/events probe
-----------------------
``discover_runnables_and_events`` greps every ``*.arxml`` file shipped in the
archive for ``RUNNABLE-ENTITY`` and ``*-EVENT`` elements. None exist anywhere
in the package (not just scoped to Epb) -- confirming the AI interface spec
is a pure application-interface catalog with no internal behavior modeling.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.harness import source_export, source_files
from tools.harness.source_emit import build_subset_tree
from tools.harness.source_facts import (
    APP_DT_FILE,
    CHASSIS_FILE,
    COMPU_FILE,
    PORT_IF_FILE,
    PORT_PROTO_FILE,
    REQUIRED_UPSTREAM_FILES,
    UNIT_FILE,
    UPSTREAM_ARCHIVE_FILENAME,
    _discover_epb_ports,
    _epb_composition,
    _epb_connector_facts,
    _local,
    _parse,
    _resolve_port,
    _resolve_units,
    _upstream_port_directions,
)

# --------------------------------------------------------------------------
# Upstream package identity. ``--verify-upstream`` does not consult the zip
# digest: its pass/fail is reproducing the extraction, and a *different*
# archive is caught because its extraction won't match the committed subset.
# ``--regenerate`` *replaces* the committed subset, so that argument does not
# hold for it: it refuses any archive whose SHA-256 is not this constant,
# because the TRUSTED derived file may be written from the one upstream its
# provenance names and from nothing else. ``--build`` refuses it too.
# --------------------------------------------------------------------------
UPSTREAM_ZIP_SHA256 = "29cd98b3021533d32bf2bf352237c9886da8a3594d5d297a3443e3cf99d7d863"

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REFERENCE_PATH = REPO_ROOT / "reference" / "epb"
DERIVED_SUBSET_RELATIVE_PATH = "arch/Epb_ConfigI.arxml"
PROVENANCE_RELATIVE_PATH = "PROVENANCE.md"


# --------------------------------------------------------------------------
# Runnables/events probe
# --------------------------------------------------------------------------


def discover_runnables_and_events(upstream_dir: Path) -> dict:
    """Search every *.arxml file in the upstream directory for
    RUNNABLE-ENTITY / *-EVENT elements. Returns a dict with the finding.
    """
    per_file: dict[str, int] = {}
    total = 0
    for path in sorted(upstream_dir.glob("*.arxml")):
        try:
            root = _parse(path)
        except ET.ParseError:
            continue
        count = 0
        for elem in root.iter():
            local = _local(elem.tag)
            if local == "RUNNABLE-ENTITY" or local.endswith("-EVENT") or local == "EVENTS":
                count += 1
        if count:
            per_file[path.name] = count
            total += count
    return {"found": total > 0, "total": total, "per_file": per_file}


# --------------------------------------------------------------------------
# Extraction: the facts are read, then written
# --------------------------------------------------------------------------


def extract_subset(upstream_dir: Path) -> str:
    """Deterministically extract the Epb Config-I subset from an upstream
    AISpecification directory and return the serialized ARXML text."""
    missing = [f for f in REQUIRED_UPSTREAM_FILES if not (upstream_dir / f).is_file()]
    if missing:
        raise FileNotFoundError(
            "upstream directory is missing expected AI-Specification files: " + ", ".join(missing)
        )

    chassis_root = _parse(upstream_dir / CHASSIS_FILE)
    port_proto_root = _parse(upstream_dir / PORT_PROTO_FILE)
    port_if_root = _parse(upstream_dir / PORT_IF_FILE)
    app_dt_root = _parse(upstream_dir / APP_DT_FILE)
    compu_root = _parse(upstream_dir / COMPU_FILE)
    unit_root = _parse(upstream_dir / UNIT_FILE)

    connector_facts = _epb_connector_facts(chassis_root)
    discovered = _discover_epb_ports(connector_facts)

    port_facts = [
        _resolve_port(d, port_proto_root, port_if_root, app_dt_root, compu_root)
        for d in discovered.values()
    ]
    if not port_facts:
        raise ValueError("extraction found zero Epb-connected ports -- upstream structure changed?")

    composition = _epb_composition(chassis_root, connector_facts)
    tree_root = build_subset_tree(
        port_facts,
        connector_facts,
        composition,
        _upstream_port_directions(chassis_root),
        _resolve_units(port_facts, unit_root),
    )
    xml_bytes = ET.tostring(tree_root, encoding="unicode", xml_declaration=False)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + xml_bytes + "\n"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# Verification modes
# --------------------------------------------------------------------------


@dataclass
class VerifyResult:
    ok: bool
    message: str


_PROVENANCE_CHECKSUM_RE = re.compile(r"Epb_ConfigI\.arxml[`*\s]*SHA-256[:\s`*]*([0-9a-fA-F]{64})")


def _expected_checksum_from_provenance(provenance_text: str) -> str | None:
    m = _PROVENANCE_CHECKSUM_RE.search(provenance_text)
    return m.group(1).lower() if m else None


def verify_offline(reference_path: Path) -> VerifyResult:
    """Default, clean-checkout-safe check: does the committed derived subset
    match the checksum recorded in PROVENANCE.md?"""
    subset_path = reference_path / DERIVED_SUBSET_RELATIVE_PATH
    provenance_path = reference_path / PROVENANCE_RELATIVE_PATH

    if not subset_path.is_file():
        return VerifyResult(False, source_files.missing_message(subset_path))
    if not provenance_path.is_file():
        return VerifyResult(False, f"missing provenance record: {provenance_path}")

    provenance_text = provenance_path.read_text(encoding="utf-8")
    expected = _expected_checksum_from_provenance(provenance_text)
    if expected is None:
        return VerifyResult(False, "PROVENANCE.md does not record an Epb_ConfigI.arxml SHA-256")

    actual = sha256_file(subset_path)
    if actual != expected:
        return VerifyResult(
            False,
            f"checksum mismatch: committed file hashes to {actual}, "
            f"PROVENANCE.md records {expected} -- subset may be tampered",
        )
    return VerifyResult(True, f"offline verify OK ({actual})")


class UpstreamArchiveError(Exception):
    """The upstream archive cannot be opened, does not hold the required
    AI-Specification members, or does not extract; the message is the
    ``VerifyResult`` text."""


def _extract_from_archive(archive_path: Path) -> str:
    """:func:`extract_subset` over ``REQUIRED_UPSTREAM_FILES`` flat-extracted
    from the archive into a temporary directory -- the one archive-handling
    step shared by :func:`verify_upstream` and :func:`regenerate`, so that
    both read the upstream the same way. Raises :class:`UpstreamArchiveError`
    for an absent or invalid archive, one missing a required member, or one
    the extractor refuses."""
    if not archive_path.is_file():
        raise UpstreamArchiveError(f"upstream archive not found: {archive_path}")
    try:
        zf = zipfile.ZipFile(archive_path)
    except zipfile.BadZipFile:
        raise UpstreamArchiveError(f"not a valid zip archive: {archive_path}") from None

    with tempfile.TemporaryDirectory(prefix="epb_upstream_") as tmp:
        tmp_path = Path(tmp)
        with zf:
            members = {
                Path(n).name: n
                for n in zf.namelist()
                if not n.endswith("/") and Path(n).name in REQUIRED_UPSTREAM_FILES
            }
            missing = sorted(set(REQUIRED_UPSTREAM_FILES) - set(members))
            if missing:
                raise UpstreamArchiveError(
                    "archive does not contain the expected AI-Specification "
                    f"files (found {len(members)}/{len(REQUIRED_UPSTREAM_FILES)}; "
                    f"missing {', '.join(missing)}) -- wrong or corrupted upstream archive"
                )
            for basename, n in members.items():
                zf.extract(n, tmp_path)
                extracted = tmp_path / n
                flat_target = tmp_path / basename
                if extracted != flat_target:
                    flat_target.write_bytes(extracted.read_bytes())
        try:
            return extract_subset(tmp_path)
        except Exception as exc:  # surface as a failure
            raise UpstreamArchiveError(f"extraction failed against given archive: {exc}") from exc


def verify_upstream(archive_path: Path, reference_path: Path) -> VerifyResult:
    """Reproduce the extraction from the given upstream archive and confirm
    it matches the committed derived subset."""
    subset_path = reference_path / DERIVED_SUBSET_RELATIVE_PATH
    if not subset_path.is_file():
        return VerifyResult(False, source_files.missing_message(subset_path))
    committed_hash = sha256_file(subset_path)

    try:
        reproduced_text = _extract_from_archive(archive_path)
    except UpstreamArchiveError as exc:
        return VerifyResult(False, str(exc))

    reproduced_hash = sha256_text(reproduced_text)
    if reproduced_hash != committed_hash:
        return VerifyResult(
            False,
            f"reproduced extraction hashes to {reproduced_hash}, committed "
            f"subset hashes to {committed_hash} -- archive content does not "
            "reproduce the committed derived subset",
        )
    return VerifyResult(True, f"upstream reproduction OK ({reproduced_hash})")


def regenerate(archive_path: Path, out_path: Path) -> VerifyResult:
    """The write mode: run :func:`extract_subset` over the archive's required
    members and write the result to ``out_path``, reporting its SHA-256 and
    the archive's. "Repair the extractor, regenerate the file" is a command
    rather than a procedure -- the derived subset is never edited by hand (the
    remediation's rule). The archive must be the upstream the subset's
    provenance names: its SHA-256 is checked against ``UPSTREAM_ZIP_SHA256``
    and any other archive is refused, since this mode *replaces* the TRUSTED
    file rather than checking it against it. Nothing is written when the
    archive, the extraction or the output directory fails."""
    if not archive_path.is_file():
        return VerifyResult(False, f"upstream archive not found: {archive_path}")
    archive_hash = sha256_file(archive_path)
    if archive_hash != UPSTREAM_ZIP_SHA256:
        return VerifyResult(
            False,
            f"archive {archive_path} hashes to {archive_hash}, not the upstream "
            f"{UPSTREAM_ARCHIVE_FILENAME} ({UPSTREAM_ZIP_SHA256}) the derived subset "
            "is derived from -- refusing to regenerate from it",
        )
    if not out_path.parent.is_dir():
        return VerifyResult(False, f"output directory does not exist: {out_path.parent}")
    try:
        text = _extract_from_archive(archive_path)
    except UpstreamArchiveError as exc:
        return VerifyResult(False, str(exc))
    out_path.write_bytes(text.encode("utf-8"))
    return VerifyResult(
        True, f"regenerated {out_path} ({sha256_text(text)}) from archive {archive_hash}"
    )


def _write_whole(path: Path, content: bytes) -> None:
    """Write ``path`` in one step: it has all of ``content`` or does not change."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    try:
        partial.write_bytes(content)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def build_files(archive_path: Path, root: Path = REPO_ROOT) -> VerifyResult:
    """Write the two files of :mod:`tools.harness.source_files` below ``root``, from the archive
    and the authored document. Every check comes before the first write, and when the second write
    fails the first file is removed again, so a refusal changes nothing. A file that already has
    the right content is left alone."""
    if not archive_path.is_file():
        return VerifyResult(
            False,
            f"upstream archive not found: {archive_path} -- download {source_files.UPSTREAM_URL}",
        )
    written: list[Path] = []
    try:
        archive_hash = sha256_file(archive_path)
        if archive_hash != UPSTREAM_ZIP_SHA256:
            return VerifyResult(
                False,
                f"archive {archive_path} hashes to {archive_hash}, not to {UPSTREAM_ZIP_SHA256} "
                f"-- refusing to build from it; the right archive is {source_files.UPSTREAM_URL}",
            )
        subset = _extract_from_archive(archive_path).encode("utf-8")
        authored = (root / source_export.AUTHORED_PATH).read_bytes()
        export = source_export.build_known_good_export(subset, authored)
        contents = {source_files.DERIVED_SUBSET: subset, source_files.KNOWN_GOOD_EXPORT: export}

        for file, content in contents.items():
            digest = hashlib.sha256(content).hexdigest()
            if digest != file.sha256:
                return VerifyResult(
                    False,
                    f"the built {file.path} hashes to {digest}, not to {file.sha256} -- "
                    f"has {source_export.AUTHORED_PATH} or the extractor been changed?",
                )
        present = [file for file in contents if os.path.lexists(root / file.path)]
        for file in present:
            path = root / file.path
            if not path.is_file() or path.read_bytes() != contents[file]:
                return VerifyResult(
                    False,
                    f"{path} is already there with other content -- refusing to replace it; "
                    "move it away and run the command again",
                )
        for file, content in contents.items():
            if file not in present:
                _write_whole(root / file.path, content)
                written.append(root / file.path)
    except BaseException as exc:
        for path in written:
            path.unlink(missing_ok=True)
        if isinstance(exc, (UpstreamArchiveError, ValueError, OSError)):
            return VerifyResult(False, f"cannot build the files: {exc}")
        raise
    return VerifyResult(
        True,
        "\n".join(
            f"{'already there' if file in present else 'wrote'}: {root / file.path} ({file.sha256})"
            for file in contents
        ),
    )


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.harness.source",
        description=__doc__.splitlines()[0],
    )
    parser.add_argument(
        "reference_path",
        nargs="?",
        default=DEFAULT_REFERENCE_PATH,
        help=f"path to the reference tree (default: {DEFAULT_REFERENCE_PATH})",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--verify-upstream",
        metavar="ARCHIVE",
        help="path to the upstream AUTOSAR_MOD_AISpecification.zip; reproduces "
        "the extraction and confirms it matches the committed derived subset",
    )
    modes.add_argument(
        "--regenerate",
        metavar="ARCHIVE",
        help="path to the upstream AUTOSAR_MOD_AISpecification.zip; runs the "
        "extraction and writes the derived subset to --out (the one way to "
        "change the derived subset, which is never edited by hand)",
    )
    modes.add_argument(
        "--build",
        metavar="ARCHIVE",
        help="path to the upstream AUTOSAR_MOD_AISpecification.zip; builds the two files that the "
        f"public repository does not contain, {source_files.DERIVED_SUBSET.path} and "
        f"{source_files.KNOWN_GOOD_EXPORT.path}, in this checkout",
    )
    parser.add_argument(
        "--out",
        metavar="PATH",
        help="with --regenerate: where to write the derived subset, e.g. "
        f"{DEFAULT_REFERENCE_PATH / DERIVED_SUBSET_RELATIVE_PATH}",
    )
    args = parser.parse_args(argv)
    if bool(args.regenerate) != bool(args.out):
        parser.error("--regenerate and --out go together")
    if args.build is not None and args.reference_path is not DEFAULT_REFERENCE_PATH:
        parser.error("--build writes to this checkout and takes no reference path")

    reference_path = Path(args.reference_path)
    if args.regenerate:
        result = regenerate(Path(args.regenerate), Path(args.out))
    elif args.build is not None:
        result = build_files(Path(args.build))
    elif args.verify_upstream:
        result = verify_upstream(Path(args.verify_upstream), reference_path)
    else:
        result = verify_offline(reference_path)

    status = "PASS" if result.ok else "FAIL"
    print(f"[{status}] {result.message}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
