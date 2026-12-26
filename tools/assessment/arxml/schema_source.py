"""The official schema as a *source*, not a path.

The schema is licensed content and never enters this repository. What this module produces is the
thing that *can* be committed: the operator's declaration of which release they pointed at, plus the
SHA-256 of every file in the resolved import closure. Same trade `reference/epb/PROVENANCE.md`
already makes for the upstream release package -- the licensed bytes stay out, the digest goes in.

Four decisions carry the module, and in each of them the obvious implementation is wrong in a way a
green test suite would not show.

**The path comes from trusted configuration only.** An explicit argument or a `XAVET_ARXML_SCHEMA_*`
environment variable -- never a workspace file, never a profile, never anything derived from assessed
content. The service executable path follows the same rule, for the same reason: an
assessment workspace holds content the assessed party influenced, and a resolver that consulted one
would let them choose which schema their own artifact is judged against. The rule is enforced by
construction: nothing here can *name* a workspace, so there is no path to weaken later.

**Entry, release and source label are declared, never inferred.** A directory holding several
releases is a normal working state, and picking one by sort order would silently decide which release
the assessment claims. Neither is the release readable from the document: this project's own two
reference files declare only the `r4.0` namespace, common to the whole 4.x line. So a missing
declaration is a refusal, not a default -- a default here would fabricate provenance, and `valid`
means *valid against the release the operator named* and nothing stronger.

**The schema is a closure, not a file.** A release `import`s: a directory cannot pin what was used,
because two runs quoting the same directory can validate against different bytes. Digests therefore
cover every file the entry transitively reaches, keyed by path **relative to the schema directory**
rather than by basename -- a real release nests, two imported files can both be called `types.xsd`,
and a basename-keyed map would silently drop one while going on claiming the closure was complete.
Containment is judged on the **real** path, after symlink resolution, because a symlink inside the
directory pointing out of it is exactly what a comparison of unresolved prefixes waves through.

**Resolution reaches no network, ever.** An `import` that quietly fetches
`http://www.w3.org/2001/xml.xsd` makes a run non-reproducible, dependent on connectivity, and quietly
outbound from a machine handling assessment material. An `import` with no location at all is refused
for a subtler version of the same reason: it would be resolved by whatever catalog the validator
carries, so the closure would describe the library rather than the bytes the operator supplied.

The closure is walked **here**, over `schemaLocation` attributes read through the hardened loader,
rather than delegated to the optional validator library. Deliberate: the closure is what the record
pins, and it must be resolved identically whether or not the `xsd` extra is installed -- most of all
in the `validator-unavailable` case, whose schema block the record still has to carry.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Mapping, Optional, Union

from tools.assessment import _filesystem
from tools.assessment.arxml import loading

#: The XML Schema namespace. A closure member has to *be* a schema document; digesting whatever the
#: path happened to point at would make the recorded closure a list of files rather than a
#: description of a schema.
SCHEMA_NAMESPACE = "http://www.w3.org/2001/XMLSchema"

#: The four elements that carry a `schemaLocation`. `include`/`redefine`/`override` reach the same
#: namespace and `import` reaches another, but all four pull a file into the closure, so all four are
#: followed -- the distinction matters to a validator and not at all to a digest.
LOCATION_BEARING_ELEMENTS = frozenset({"import", "include", "redefine", "override"})

#: The attribute naming the file. Unprefixed on every one of the four elements.
LOCATION_ATTRIBUTE = "schemaLocation"

#: Trusted configuration, and the only configuration. Named here so the command surface (task 6) and
#: the documentation quote one definition rather than three.
ENV_SCHEMA_DIR = "XAVET_ARXML_SCHEMA_DIR"
ENV_SCHEMA_ENTRY = "XAVET_ARXML_SCHEMA_ENTRY"
ENV_SCHEMA_RELEASE = "XAVET_ARXML_SCHEMA_RELEASE"
ENV_SCHEMA_SOURCE = "XAVET_ARXML_SCHEMA_SOURCE"

#: No schema was resolved at all: no directory was configured, the configured one is not a
#: directory, or the operator declared no entry, release or source label. In every case there is
#: nothing to attribute a verdict to, so the schema block is `None` -- which is exactly the record's
#: `schema: null` shape.
REASON_SCHEMA_UNAVAILABLE = "schema-unavailable"

#: A directory resolved and was declared, but the import closure could not be resolved inside it: a
#: member is missing, is not a schema, escapes the directory, or names a location this project will
#: not fetch. The schema block survives, carrying the operator's declaration and **no digests at
#: all** -- losing the declared release because the closure failed would discard the provenance the
#: record exists to hold, while keeping the digests resolved before the failure would present a
#: partial closure in the shape of a complete one (see :func:`_closure_digests`).
REASON_SCHEMA_INCOMPLETE = "schema-incomplete"

#: The closed set of reasons a *schema source* can be blocked for. The other two blocked reasons in
#: this milestone belong elsewhere on purpose: `validator-unavailable` is task 4's, because a schema
#: source cannot know whether a validator exists, and `document-unreadable` is the loader's, because
#: it is per document rather than per run.
SCHEMA_RESOLUTION_REASONS = frozenset({REASON_SCHEMA_UNAVAILABLE, REASON_SCHEMA_INCOMPLETE})

#: Anything of the form `scheme:` at the start of a location -- `http:`, `https:`, `file:`, `urn:`.
#: Matched rather than a bare `"://" in location` check so a scheme-only URI is caught too.
_URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


@dataclass(frozen=True)
class SchemaSource:
    """One resolved schema: what the operator declared, and what was actually read.

    `entry` and every key of `closure_digests` are paths **relative to the schema directory**,
    POSIX-separated and normalized, with no `.` or `..` segment. Relative rather than bare basenames
    because a real release nests: two imported files can both be called `types.xsd` in different
    subdirectories, and an entry may itself live below the directory root. Keying by basename would
    collide the first pair -- dropping a digest while the record claimed completeness -- and could not
    name the second at all.

    `release` and `source_label` are the operator's words, carried through untouched. Nothing here
    reads them out of the schema: this project's own reference files declare only the `r4.0`
    namespace, common to the whole 4.x line, so an inferred release would be a guess presented as
    provenance.
    """

    entry: str
    release: str
    source_label: str
    closure_digests: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SchemaResolution:
    """The outcome of one resolution: a schema, a refusal, or both.

    "Both" is the case worth stating. `schema` is present whenever a schema *directory* resolved and
    was declared -- even when the closure failed -- and is `None` only when nothing resolved at all.
    That is the record's second nullability invariant, held at its source rather than reconstructed
    downstream.

    `directory` is the **resolved** schema directory, present whenever one resolved at all -- even
    where no entry was declared and `schema` is therefore `None`. It exists so that a caller which
    has to open a closure member (`schema_validation.py` builds a validator from the entry) opens it
    inside the very directory these digests were taken from, rather than re-deriving a path that a
    changed symlink could point somewhere else. It is an absolute path on the operator's machine and
    therefore **never serialized**: a record carries `entry` and `closure_digests`, which are
    relative by construction, and nothing else about where the schema lives.
    """

    schema: Optional[SchemaSource]
    reason: Optional[str] = None
    detail: Optional[str] = None
    directory: Optional[Path] = None

    def __post_init__(self) -> None:
        if self.reason is not None and self.reason not in SCHEMA_RESOLUTION_REASONS:
            raise ValueError(f"unknown schema-resolution reason: {self.reason!r}")
        if self.reason is None and self.schema is None:
            raise ValueError("a resolution with no reason must carry a schema")


def resolve_schema_source(
    *,
    schema_dir: Optional[Union[str, Path]] = None,
    entry: Optional[str] = None,
    release: Optional[str] = None,
    source_label: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
) -> SchemaResolution:
    """Resolve the schema named by trusted configuration, or say why it could not be.

    Never raises for a configuration this cannot satisfy: "we tried and could not" is evidence the
    gate model acts on, so every failure here is a returned `blocked` outcome. The only exception a
    caller can see is the `ValueError` a hand-built :class:`SchemaResolution` raises for an invented
    reason, which is a programming error rather than an outcome.
    """
    settings = os.environ if environ is None else environ

    directory = _declared(schema_dir, settings, ENV_SCHEMA_DIR)
    if directory is None:
        return _unavailable(
            f"no schema directory was named; supply an explicit directory or {ENV_SCHEMA_DIR}"
        )
    resolved_dir = Path(directory).expanduser()
    try:
        resolved_dir = _filesystem.resolve(resolved_dir)
    except (OSError, ValueError):
        # Two exception types for one act: a symlink loop is an `OSError` whose message holds the
        # *absolute* path, and a NUL byte in the path is a `ValueError`. Either one escaping would
        # break the "never raises for a configuration it cannot satisfy" contract, and the first
        # would print the operator's filesystem in a traceback.
        return _unavailable("the named schema directory could not be resolved")
    if not _filesystem.is_dir(resolved_dir):
        return _unavailable("the named schema directory is not a directory")

    declared_entry = _declared(entry, settings, ENV_SCHEMA_ENTRY)
    if declared_entry is None:
        return _unavailable(
            f"no schema entry was named; supply an explicit entry or {ENV_SCHEMA_ENTRY}. "
            "The entry is never guessed from the directory's contents",
            resolved_dir,
        )
    declared_release = _declared(release, settings, ENV_SCHEMA_RELEASE)
    if declared_release is None:
        return _unavailable(
            f"no schema release was named; supply an explicit release or {ENV_SCHEMA_RELEASE}",
            resolved_dir,
        )
    declared_source = _declared(source_label, settings, ENV_SCHEMA_SOURCE)
    if declared_source is None:
        return _unavailable(
            f"no schema source-label was named; supply an explicit label or {ENV_SCHEMA_SOURCE}",
            resolved_dir,
        )

    normalized_entry = _normalized(declared_entry)
    if not _is_relative_key(normalized_entry):
        # Refused *here*, where the operator's own words are still the subject, rather than left to
        # the containment check below. An absolute or `..`-bearing entry becomes `SchemaSource.entry`
        # otherwise -- a field documented as carrying no `.` or `..` segment, and pinned to that by
        # the committed schemas -- so the record would be unwritable and the operator would meet a
        # schema-validation dump instead of the option they mistyped. The detail names the option and
        # the variable and never the value: an absolute entry *is* a path on the operator's machine.
        return _unavailable(
            f"the schema entry must be a path relative to the schema directory, with no '..' "
            f"segment; supply an explicit entry or {ENV_SCHEMA_ENTRY} in that form",
            resolved_dir,
        )
    digests, incomplete = _closure_digests(resolved_dir, normalized_entry)
    schema = SchemaSource(
        entry=normalized_entry,
        release=declared_release,
        source_label=declared_source,
        closure_digests=digests,
    )
    if incomplete is not None:
        return SchemaResolution(
            schema=schema,
            reason=REASON_SCHEMA_INCOMPLETE,
            detail=incomplete,
            directory=resolved_dir,
        )
    return SchemaResolution(schema=schema, directory=resolved_dir)


def _unavailable(detail: str, directory: Optional[Path] = None) -> SchemaResolution:
    return SchemaResolution(
        schema=None, reason=REASON_SCHEMA_UNAVAILABLE, detail=detail, directory=directory
    )


def _declared(
    argument: Optional[Union[str, Path]], settings: Mapping[str, str], variable: str
) -> Optional[str]:
    """The argument, else the environment variable, else nothing.

    A blank value is no value in either position: an empty string reaching this from a shell that
    exported a variable it never set would otherwise become a declared release of `""`, which is an
    unattributed verdict wearing an attributed one's shape.
    """
    for candidate in (argument, settings.get(variable)):
        if candidate is None:
            continue
        text = str(candidate).strip()
        if text:
            return text
    return None


def _normalized(entry: str) -> str:
    """`entry` as a POSIX-separated path with its `.` segments removed.

    `..` segments are **kept**, not resolved away: for a closure member they are resolved against the
    filesystem afterwards, so that a link out of the directory is caught by the containment check on
    the real path rather than quietly rewritten into a path that stays inside.
    """
    parts = [part for part in PurePosixPath(entry.replace("\\", "/")).parts if part != "."]
    return "/".join(parts)


def _is_relative_key(path: str) -> bool:
    """Whether `path` is the shape a record may carry: relative, with no `.` or `..` segment.

    The same rule the committed schemas state as their `relative_path` pattern, held here so a value
    that could not be written is refused where the operator can still be told which option to fix.
    """
    if not path or path.startswith("/") or PurePosixPath(path).is_absolute():
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def _closure_digests(root_dir: Path, entry: str) -> tuple[dict[str, str], Optional[str]]:
    """Walk the closure from `entry`, returning its digests or the reason it is incomplete.

    An incomplete closure yields **no digests at all**, not the ones resolved before the failure: a
    partial map is a complete-looking record of a schema nobody validated against, and the caller is
    owed either a whole closure or a named refusal.
    """
    pending: list[tuple[str, Optional[str]]] = [(entry, None)]
    digests: dict[str, str] = {}
    while pending:
        relative, importer = pending.pop()
        if relative in digests:
            continue
        member = _contained(root_dir, relative)
        if member is None:
            return {}, _unreachable_detail(relative, importer)
        try:
            document = loading.load_document(member, require_root=None)
        except loading.LoadError:
            # The loader's reason is deliberately not carried through. It is finer-grained than
            # anything an assessor acts on here, and a message written by a parser is exactly the
            # habit that would later let a *schema* validator's message reach a finding.
            return {}, _unreadable_detail(relative)
        if document.root.tag != f"{{{SCHEMA_NAMESPACE}}}schema":
            return {}, f"the closure member {relative!r} is not a schema document"
        digests[relative] = document.digest
        for location in _locations(document):
            resolved = _member_relative(root_dir, relative, location)
            if resolved is None:
                return {}, _unreachable_detail(None, relative)
            pending.append((resolved, relative))
    return dict(sorted(digests.items())), None


def _unreachable_detail(relative: Optional[str], importer: Optional[str]) -> str:
    """Why a member could not be reached, naming only paths relative to the schema directory.

    Never the raw location and never an absolute path: a record and a console line both travel, and
    neither may carry the operator's filesystem or a fragment of a licensed document.
    """
    if relative is not None and importer is None:
        return f"the schema entry {relative!r} could not be reached inside the schema directory"
    if relative is not None:
        return (
            f"the closure member {relative!r}, imported by {importer!r}, could not be reached "
            "inside the schema directory"
        )
    return (
        f"an import declared by {importer!r} names a location outside the schema directory, or "
        "one this project will not fetch"
    )


def _unreadable_detail(relative: str) -> str:
    return f"the closure member {relative!r} could not be read"


def _locations(document: loading.LoadedDocument) -> list[str]:
    """Every `schemaLocation` the document declares, in document order.

    A location-bearing element **without** the attribute is reported as an empty string rather than
    skipped, so the caller refuses it: such an `import` is resolved by whatever catalog the validator
    carries, which would make the closure describe the library instead of the operator's bytes.

    The namespace is compared by *equality* through :func:`loading.namespace_uri`, the same way the
    caller compares the root element's. It used to be a `startswith` over the whole tag, which is a
    prefix test where an equality one is meant: before `expat` 2.4.5 a namespace URI is an
    unvalidated value, so `xmlns:v="http://www.w3.org/2001/XMLSchema}vendor"` produced a tag that
    passed the prefix test and let a vendor `<v:import>` add a member to -- or, writing no
    `schemaLocation`, refuse -- the digested import closure. Two spellings of "is this element in
    that namespace" are two rules.
    """
    locations: list[str] = []
    for element in document.root.iter():
        tag = element.tag
        if not isinstance(tag, str) or loading.namespace_uri(tag) != SCHEMA_NAMESPACE:
            continue
        if loading.local_name(tag) not in LOCATION_BEARING_ELEMENTS:
            continue
        locations.append(element.get(LOCATION_ATTRIBUTE, "").strip())
    return locations


def _member_relative(root_dir: Path, importer: str, location: str) -> Optional[str]:
    """`location`, as declared by `importer`, turned into a path relative to `root_dir`.

    `None` for anything this project will not follow: an empty location, a URI with a scheme, an
    absolute path, or a target whose real path lies outside the directory.

    The key is taken from the **resolved** path rather than from the declared one, so that two
    spellings of the same file -- `a/../b/types.xsd` and `b/types.xsd` -- collapse to one closure
    entry instead of two digests of identical bytes.
    """
    if not location or _URI_SCHEME.match(location) or location.startswith("/"):
        return None
    base = PurePosixPath(importer).parent
    candidate = _normalized(str(base / location.replace("\\", "/")))
    real = _contained(root_dir, candidate)
    if real is None:
        return None
    return real.relative_to(root_dir).as_posix()


def _contained(root_dir: Path, relative: str) -> Optional[Path]:
    """The file `relative` names inside `root_dir`, or `None` if it is not a file inside it.

    Containment is judged on the **real** path: a symlink inside the directory pointing out of it is
    exactly the case a prefix comparison on the unresolved path would wave through, and following one
    would digest a file the operator never named.
    """
    if not relative or relative.startswith("/") or PurePosixPath(relative).is_absolute():
        return None
    candidate = root_dir.joinpath(*PurePosixPath(relative).parts)
    try:
        real = _filesystem.resolve(candidate)
    except (OSError, ValueError):
        # A closure member that is a symlink loop is an `OSError` (whose message quotes the absolute
        # path) and a NUL byte in a `schemaLocation` is a `ValueError`; either escaping here would
        # turn a `schema-incomplete` block into an uncaught exception out of the middle of a run.
        return None
    if real != root_dir and root_dir not in real.parents:
        return None
    if not _filesystem.is_file(real):
        return None
    return real
