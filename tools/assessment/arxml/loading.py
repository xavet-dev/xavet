"""Hardened XML loading for input this project did not write.

`xavet arxml validate` can be pointed at a file supplied by the party being assessed, and the
validator that reads it next parses with the same `ElementTree`/`expat` stack that defends against
none of the classic document attacks. So the limits live here, at the boundary, rather than in
whatever component happens to read a document first. Every one of them is stated in this module's
docstring table below, given a named constant, and given its own refusal reason.

Three decisions are worth the words, because in each the obvious implementation is wrong in a way a
green test suite would not show:

**A refusal is named and complete; there is no partial result.** `load_document` either returns a
whole :class:`LoadedDocument` or raises :class:`LoadError` carrying one reason from a closed set. It
never returns a truncated tree, a "best effort" root, or a document flagged as suspect -- a caller
holding half a document cannot tell which half is missing, and the one thing an assessor must never
do is conclude from an artifact that was quietly cut short. This is also why the byte limit is
checked against `stat()` **before a single byte is read**: an oversized document is refused without
this loader ever parsing, decoding or holding it. That is a statement about `load_document` and
about nothing else -- :func:`document_digest` is a separate entry point and deliberately *does*
stream a refused document whole, because the record has to name which document went unchecked and a
digest is the only way to name it.

**A DTD is refused rather than handled.** Entity expansion (`billion-laughs`, quadratic blowup) and
external entity references (a candidate document that reads `/etc/passwd`, or fetches a URL) are all
reached through the same door: a document type declaration. `expat` expands internal entities by
default and needs an explicitly installed handler to be stopped, so the handlers here refuse at the
*declaration* -- strictly before any reference to the declared entity can be expanded -- and the
refusal is classified by what the declaration asked for: an external DTD or an external entity is
`external-reference-refused`, an internal entity declaration is `entity-declaration-refused`, and a
subset that declares neither is still `doctype-not-permitted`. An AUTOSAR export has no legitimate
use for any of the three, so nothing is lost by refusing all of them and a great deal is lost by
resolving one.

**Import resolution and entity resolution both stay inside this process.** Nothing here opens a
socket, and the only file opened is the document named by the caller -- asserted by the tests, not
merely intended. `ExternalEntityRefHandler` is installed *because* leaving it unset would make the
guarantee depend on a library default rather than on this module.

**A document in an encoding that cannot be read is unreadable, not malformed.** A document
names its own encoding, and `expat` asks Python for every one that it does not know itself. Python
has no codec for some names, and `expat` cannot use every codec that Python has: Shift_JIS and the
other multi-byte encodings are real ones that a tool can write. The refusal is `file-unreadable`.
`not-well-formed` would be a verdict about a document that nobody has read, and such a document can
be valid. Two kinds of documents need more than the parser's own refusal:

* `expat` takes ISO-2022-JP and HZ for encodings with one byte for each character. A document in one
  of them that holds only ASCII is read. The first byte that switches to another character set stops
  the parser, and the document is unreadable from there. An error before that byte is a real one.
  What follows the byte is not checked: tools write sequences that are not in the standard.
* `expat` cannot find the declaration of a document that is saved as UTF-32 or EBCDIC. The loader
  spells that declaration in ASCII, and the document is unreadable when `expat` refuses the
  encoding in it. If it declares no encoding, or one that the bytes contradict, such as UTF-8, it is
  `not-well-formed`, which is what XML says about it.

**Every spelling of UTF-8 is UTF-8.** `expat` knows only the name `UTF-8`, and a table of single
bytes, which is all that Python gives it for `utf8`, cannot hold the rest of the encoding. So the
parser is told to read UTF-8 when Python's registry says that the declared name means it: `utf8`,
`utf_8` and `utf-8-sig` in any case. It is the same parser with the same handlers and the same
bytes. Bytes that are not UTF-8 are `not-well-formed`, also with an old `expat` that accepts them.

**Only a regular file is a document.** Both entry points refuse anything else -- a FIFO, a device
node, a directory, a socket -- *before* they open it, because the byte limit that makes the rest of
this module safe is derived from `stat()` and `stat()` reports `st_size == 0` for every one of them.
A FIFO with no writer blocks inside `open()` forever; `/dev/zero` never returns EOF, so a streaming
read of it never terminates. Neither is a size to compare against a limit, so neither can be refused
by one: the file *type* has to be the check. A shell glob over a delivered artifact directory is
exactly how one of these reaches the verb, and a tool that hangs with no output and no timeout is
worse than one that refuses. `document_digest` additionally stops once it has read more than the
size `stat()` reported (plus one chunk of slack), because `stat()` and `open()` are two calls and
what the second one opened need not be what the first one measured. For the same reason the open is
`_filesystem.regular_only`, which does not wait for a pipe that took the name in between.

The five limits, matching the plan's table exactly:

===================== ============================ ===============================================
Limit                 Constant                     Refusal reason
===================== ============================ ===============================================
document bytes        `MAX_DOCUMENT_BYTES`         `document-too-large`
nesting depth         `MAX_NESTING_DEPTH`          `nesting-too-deep`
total elements        `MAX_ELEMENT_COUNT`          `too-many-elements`
entity declarations   `MAX_ENTITY_DECLARATIONS`    `entity-declaration-refused`
external entities     `MAX_EXTERNAL_ENTITIES`      `external-reference-refused`
===================== ============================ ===============================================

The three *numeric* limits -- bytes, depth and elements -- are keyword arguments defaulting to their
constants, because a boundary test that had to build a two-million-element document to prove the
element cap works would not be run. The defaults are what production uses and are asserted against
the plan's numbers by the tests. The last two are **not** arguments and never will be: zero is not a
threshold to tune but a flat refusal, so `MAX_ENTITY_DECLARATIONS` and `MAX_EXTERNAL_ENTITIES` state
the policy in the table above and the handlers refuse unconditionally.
"""

from __future__ import annotations

import codecs
import hashlib
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Union
from xml.etree.ElementTree import Element
from xml.parsers import expat

from tools.assessment import _filesystem

#: Above any plausible architecture export, and checked against `stat()` before the file is opened
#: -- see this module's docstring. A document of exactly this many bytes is accepted; one byte more
#: is `document-too-large`.
MAX_DOCUMENT_BYTES = 64 * 1024 * 1024

#: AUTOSAR nests deeply but boundedly. Depth counts the root as 1, so a document whose deepest
#: element sits at exactly this depth is accepted and one level further is `nesting-too-deep`.
MAX_NESTING_DEPTH = 512

#: Bounds memory for a document held whole. Counted across the entire document, not per subtree.
MAX_ELEMENT_COUNT = 2_000_000

#: Zero, and read by no code: an entity declaration is refused unconditionally by
#: `_DocumentBuilder.entity_declaration`, so there is no threshold to compare against. The constant
#: states the policy -- and lets `test_arxml_loading.py` enumerate the five limits from this module
#: rather than from a list in the test -- but nothing computes a message or a comparison from it,
#: because a value that can only ever be zero would be a fake knob.
MAX_ENTITY_DECLARATIONS = 0

#: Zero likewise, and likewise a flat refusal rather than a threshold: an external DTD, an external
#: entity declaration and an external entity *reference* are each refused outright, so no candidate
#: document can reach the filesystem or the network through this loader.
MAX_EXTERNAL_ENTITIES = 0

#: The root element an ARXML document is required to have, by local name. Passed as `require_root`
#: and defaulted to this; `require_root=None` accepts any root, which is what lets the closure and
#: end-to-end fixtures of later tasks -- deliberately *not* AUTOSAR documents -- go through the same
#: hardened loader rather than around it.
ROOT_ELEMENT_NAME = "AUTOSAR"

#: How much `document_digest` reads per iteration. A ceiling on one read, nothing more.
DIGEST_CHUNK_BYTES = 1024 * 1024

#: The cap on a small **YAML** input read through :func:`read_bounded_bytes` -- an identity map, a
#: join configuration, a policy, a contract, a validation record. Two orders of magnitude below
#: `MAX_DOCUMENT_BYTES` because none of these documents is a model: the largest one this repository
#: commits is a few tens of kilobytes. The cap exists because three of the five inputs a comparison
#: reads "can arrive from the party being assessed alongside the export they describe", and an
#: unbounded `read_bytes()` on such a file is an unbounded allocation -- the one hole the candidate
#: ARXML has not had since M3B-1a.
MAX_YAML_INPUT_BYTES = 8 * 1024 * 1024

#: The reasons a load is refused. Closed, and in XAVET's own vocabulary: `schema_validation.py`
#: collapses every one of them into the single document-scoped `blocked` reason `document-unreadable`
#: -- the assessor is told the document could not be read, and the specific reason is a detail of the
#: refusal rather than a finding. Nothing derived from a parser's own message ever appears here.
REASON_DOCUMENT_TOO_LARGE = "document-too-large"
REASON_NESTING_TOO_DEEP = "nesting-too-deep"
REASON_TOO_MANY_ELEMENTS = "too-many-elements"
REASON_DOCTYPE_NOT_PERMITTED = "doctype-not-permitted"
REASON_ENTITY_DECLARATION_REFUSED = "entity-declaration-refused"
REASON_EXTERNAL_REFERENCE_REFUSED = "external-reference-refused"
REASON_NOT_WELL_FORMED = "not-well-formed"
REASON_UNEXPECTED_ROOT_ELEMENT = "unexpected-root-element"
REASON_FILE_UNREADABLE = "file-unreadable"

#: `expat`'s code for a declared encoding that it cannot use. Read from the parser and not from the
#: exception: Python raises a `LookupError`, a `ValueError` or a `UnicodeError` for it, which one
#: depends on the name and on the version, and a bug in a handler can raise the same classes. The
#: parser has this code only when the encoding is what stopped it.
_UNKNOWN_ENCODING = expat.errors.codes[expat.errors.XML_ERROR_UNKNOWN_ENCODING]

#: What Python calls UTF-8, with and without a byte order mark. `expat` skips the mark by itself.
_UTF_8_CODECS = frozenset({"utf-8", "utf-8-sig"})

#: `expat` reads a document that begins with one of them as UTF-16, whatever it declares.
_UTF_16_MARKS = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)

#: Codecs that `expat` accepts as a table of single bytes although they are none, and the byte that
#: starts everything that is not ASCII in them. `expat` accepts that byte in no place. A test looks
#: for other such codecs in the standard library.
_SHIFT_BYTES = {
    "hz": b"~",
    "iso2022_jp": b"\x1b",
    "iso2022_jp_1": b"\x1b",
    "iso2022_jp_2": b"\x1b",
    "iso2022_jp_2004": b"\x1b",
    "iso2022_jp_3": b"\x1b",
    "iso2022_jp_ext": b"\x1b",
}

#: Encodings in which `expat` does not recognize an XML declaration. The EBCDIC code pages
#: that Python has agree on the characters of a declaration, so one of them stands for all but the
#: Turkish cp1026, which has the double quote in another place.
_FOREIGN_CODECS = ("utf-32-le", "utf-32-be", "cp037", "cp1026")

#: How far a declaration in one of them is looked for. A usual one has less than 80 characters.
_FOREIGN_DECLARATION_BYTES = 4096

#: The closed set, as one object. Public because it *is* the classification: a reason absent from it
#: is not a reason this loader may produce, and :class:`LoadError` refuses to carry one.
LOAD_REFUSAL_REASONS = frozenset(
    {
        REASON_DOCUMENT_TOO_LARGE,
        REASON_NESTING_TOO_DEEP,
        REASON_TOO_MANY_ELEMENTS,
        REASON_DOCTYPE_NOT_PERMITTED,
        REASON_ENTITY_DECLARATION_REFUSED,
        REASON_EXTERNAL_REFERENCE_REFUSED,
        REASON_NOT_WELL_FORMED,
        REASON_UNEXPECTED_ROOT_ELEMENT,
        REASON_FILE_UNREADABLE,
    }
)


@dataclass(frozen=True)
class Location:
    """A position in a document: 1-based line, 0-based column, exactly as `expat` reports them.

    Populated for every element and for every refusal that happened while parsing, because every
    later finding is addressed by one: M3B-1a has no notion of an AUTOSAR entity, so a violation is
    located by where it is written rather than by what it names.
    """

    line: int
    column: int


@dataclass(frozen=True)
class LoadedDocument:
    """A document that passed every limit, with the addressing information later tasks need.

    `locations` is keyed by **structural path** -- the chain of local tag names with a 1-based
    positional index at each level, `/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]` -- which is the same
    addressing `SchemaViolation.path` uses. It is built during the parse because that is the only
    moment line and column information exists: an `ElementTree` node carries no position at all.

    `element_paths` is the same addressing keyed by the element object itself, so a caller holding a
    node -- the one a validator failed on, say -- can name it without re-deriving the numbering rule.
    Recorded by the same statement that builds the path rather than rebuilt by a second walk: two
    implementations of one addressing rule are free to disagree, and a disagreement here would
    silently mislocate every finding.

    `namespaces` is the prefix-to-URI map the document declares, with the default namespace under the
    empty prefix. `expat` consumes namespace declarations rather than leaving them in the tree, so
    without this a consumer could not resolve a prefixed *value* -- `xsi:type="d:Derived"` -- at all,
    and would report a schema-valid document as invalid.
    """

    path: Path
    byte_count: int
    digest: str
    root: Element
    root_tag: str
    element_count: int
    max_depth: int
    locations: Mapping[str, Location]
    element_paths: Mapping[Element, str]
    namespaces: Mapping[str, str]


class LoadError(Exception):
    """A named, complete refusal to read a document.

    Carries one `reason` from :data:`LOAD_REFUSAL_REASONS`, a `detail` written in this project's own
    words, and -- where the refusal happened during parsing -- the :class:`Location` it happened at
    and the structural `path` of the innermost element that was open at the time. Never carries a
    parser's own message: the classification is this module's, so that two documents refused for the
    same cause are reported identically however the underlying library phrases it.

    `path` exists because two of the nine reasons -- `not-well-formed` and `unexpected-root-element`
    -- are not statements that a document could not be *read*: they are statements that it is not a
    valid AUTOSAR document, which `schema_validation` reports as a violation of its own. A violation
    is addressed structurally, and the only moment that address exists is while the parse is still
    running. It is `None` where no element was open -- an empty document, or one whose very first
    token is malformed -- which is the honest answer rather than a fabricated root.

    :data:`REFUSAL_REASONS` is the set the check below consults, and it is a *class* attribute so
    that a subclass refusing for a reason of its own -- `entities.CandidateLoadError`, whose
    namespace refusal is M3B-1b's and not this module's -- states its vocabulary rather than
    re-implementing the initializer to bypass the check. :data:`LOAD_REFUSAL_REASONS` stays exactly
    what it is: this loader's own closed set, nine reasons, pinned by its own suite.
    """

    #: The reasons instances of this class may carry. Overridden by a subclass with a vocabulary of
    #: its own; never widened here, which is what keeps M3B-1a's set closed at nine.
    REFUSAL_REASONS = LOAD_REFUSAL_REASONS

    def __init__(
        self,
        reason: str,
        detail: str,
        location: Optional[Location] = None,
        path: Optional[str] = None,
    ) -> None:
        if reason not in self.REFUSAL_REASONS:
            raise ValueError(f"unknown load-refusal reason: {reason!r}")
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail
        self.location = location
        self.path = path


def _regular_file_status(document_path: Path) -> os.stat_result:
    """`stat()` for a document, refusing anything that is not a **regular file**.

    The type check is the point, and it runs before anything is opened. `st_size` is `0` for a FIFO,
    a character device, a socket and a directory alike, so every size-based limit in this module
    passes them through -- and then `open()` blocks forever on a FIFO with no writer, and a read of
    `/dev/zero` never reaches EOF. There is no size at which either could be refused, so the answer
    has to be that they are not documents at all. A symlink *to* a regular file is one, which is why
    this follows links rather than using `lstat`.
    """
    try:
        status = os.stat(document_path)
    except (OSError, ValueError):
        # `ValueError('embedded null byte')` rather than an `OSError`: a NUL in a path is refused by
        # the syscall wrapper before any errno exists. It cannot arrive through argv, but it can
        # arrive from a programmatic caller, and a refusal is this module's only answer -- an
        # escaping `ValueError` would make a document's refusal an exception in a package whose
        # whole contract is that it names refusals instead of raising them. Every path this module
        # opens is stat'ed here first, so this one guard covers them all.
        raise LoadError(
            REASON_FILE_UNREADABLE, "the document could not be opened for reading"
        ) from None
    if not stat.S_ISREG(status.st_mode):
        raise LoadError(
            REASON_FILE_UNREADABLE,
            "the document is not a regular file, so it is not one that can be read whole",
        )
    return status


def document_digest(path: Union[str, Path]) -> str:
    """The SHA-256 of a document's bytes, streamed.

    Separate from `load_document` on purpose: a document the loader *refuses* still has to be hashed,
    because the record must name which document went unchecked (the plan's `blocked` shape). A digest
    reachable only through a successful load could not do that.

    Streaming a *refused* document whole is deliberate and is about its **size**: an oversized
    document still has to be named in the record. It is not a licence to read a stream with no end,
    so the file type is checked first and the loop is bounded by the size `stat()` reported, with one
    chunk of slack for a file that legitimately grew between the two calls. A document still growing
    past that is refused rather than hashed: a digest of bytes that were changing while they were
    read describes nothing.
    """
    document_path = Path(path)
    limit = _regular_file_status(document_path).st_size + DIGEST_CHUNK_BYTES
    digest = hashlib.sha256()
    read = 0
    try:
        with open(document_path, "rb", opener=_filesystem.regular_only) as stream:
            while True:
                chunk = stream.read(DIGEST_CHUNK_BYTES)
                if not chunk:
                    break
                read += len(chunk)
                if read > limit:
                    raise LoadError(
                        REASON_FILE_UNREADABLE,
                        "the document kept growing while it was being hashed, so no digest "
                        "describes it",
                    )
                digest.update(chunk)
    except OSError:
        raise LoadError(
            REASON_FILE_UNREADABLE, "the document could not be opened for reading"
        ) from None
    return digest.hexdigest()


def read_bounded_bytes(path: Union[str, Path], *, max_bytes: int = MAX_YAML_INPUT_BYTES) -> bytes:
    """The whole of a small text input, refused by name if it is too large to be one.

    **The** stat-then-bounded-read in this package: :func:`load_document` opens by calling this, so
    the ARXML path and the small-text path cannot come to disagree about what "too large" means or
    about which reason names it. The order is the contract, not an implementation detail: the file
    type is established first, because `open()` on a FIFO blocks forever and no limit would ever be
    reached; the size is compared against `max_bytes` *before* the file is opened, so an oversized
    input is refused without being read at all; and the read itself is capped at one byte past the
    limit, which is what catches a file that grew between the two calls.

    Not an ARXML entry point -- nothing here parses -- but it belongs beside the limits rather than
    beside each caller, because "read a file somebody else may have written" is one rule and this
    module is where this project states it.
    """
    document_path = Path(path)
    byte_count = _regular_file_status(document_path).st_size
    if byte_count > max_bytes:
        raise LoadError(
            REASON_DOCUMENT_TOO_LARGE,
            f"the document is {byte_count} bytes; the limit is {max_bytes}",
        )
    try:
        with open(document_path, "rb", opener=_filesystem.regular_only) as stream:
            data = stream.read(max_bytes + 1)
    except OSError:
        raise LoadError(
            REASON_FILE_UNREADABLE, "the document could not be opened for reading"
        ) from None
    if len(data) > max_bytes:
        raise LoadError(
            REASON_DOCUMENT_TOO_LARGE,
            f"the document is over {max_bytes} bytes; the limit is {max_bytes}",
        )
    return data


def load_document(
    path: Union[str, Path],
    *,
    max_bytes: int = MAX_DOCUMENT_BYTES,
    max_depth: int = MAX_NESTING_DEPTH,
    max_elements: int = MAX_ELEMENT_COUNT,
    require_root: Optional[str] = ROOT_ELEMENT_NAME,
) -> LoadedDocument:
    """Read `path` under every limit above, or refuse with a named :class:`LoadError`.

    The order of the checks is part of the contract, not an implementation detail. The document's
    *type* is established first -- anything that is not a regular file is refused before it is
    opened, because `open()` on a FIFO blocks forever and no limit here would ever be reached -- and
    the size of the file is then compared against `max_bytes` *before* it is opened, so an oversized
    document is refused without being read at all. The tests prove the second by refusing a document
    whose contents would parse to a different reason if they were ever looked at.

    That whole sequence is :func:`read_bounded_bytes`, called rather than spelled a second time.
    This module's own rule about `local_name` and `namespace_uri` -- "nothing in this package may
    spell either half again" -- is the same rule, and it was written because a second spelling of a
    security-relevant check is a second thing to keep in step with the first.
    """
    document_path = Path(path)
    data = read_bounded_bytes(document_path, max_bytes=max_bytes)

    builder = _parse(
        data, max_depth=max_depth, max_elements=max_elements, require_root=require_root
    )
    root = builder.root
    assert root is not None  # `_parse` refuses a document with no element.
    return LoadedDocument(
        path=document_path,
        byte_count=len(data),
        digest=hashlib.sha256(data).hexdigest(),
        root=root,
        root_tag=local_name(root.tag),
        element_count=builder.element_count,
        max_depth=builder.deepest,
        locations=dict(builder.locations),
        element_paths=dict(builder.element_paths),
        namespaces=dict(builder.namespaces),
    )


# --------------------------------------------------------------------------
# Taking an `{uri}local` tag apart. The two halves are defined here, together, because they are one
# rule read two ways and a reader that split them differently is a reader that disagrees with
# itself: `namespace_uri` used to live in `entities.py` and split at the *first* separator while
# this one split at the last, so a vendor URI carrying a `}` -- `xmlns:v="http://autosar.org/schema/
# r4.0}vendor"` -- was truncated back to the AUTOSAR namespace and impersonated it. Nothing in this
# package may spell either half again; `_expat_tag` above is the only other place that knows the
# separator at all, and it puts one in rather than taking one out.
# --------------------------------------------------------------------------


def local_name(tag: str) -> str:
    """The local part of an `{uri}local` tag, or the tag itself when it carries no namespace.

    `rsplit`, because the **last** separator is the real one: a namespace URI is an attribute value
    and `expat` before 2.4.5 does not validate it, so it may contain a `}`, while an XML `Name` may
    not -- which makes the final `}` in a qualified tag the separator, always.
    """
    return tag.rsplit("}", 1)[-1]


def namespace_uri(tag: str) -> str:
    """The namespace URI of an `{uri}local` tag, or `""` for an element in no namespace at all.

    `""` is a real answer rather than a missing one: an unnamespaced element is not AUTOSAR, and the
    graph's `"<namespace-uri>|<local-name>"` tag key spells it with an empty first half so it stays
    distinguishable from every namespace that exists.

    The exact complement of :func:`local_name`, and `rsplit` for its reason: splitting at the first
    `}` truncated `"http://autosar.org/schema/r4.0}vendor"` to `"http://autosar.org/schema/r4.0"`,
    which every AUTOSAR-namespace test then accepted. One extra `xmlns:` declaration was enough to
    make a vendor element name an AUTOSAR one, supply an AUTOSAR entity's model content, and vanish
    out of the vendor histogram `unmodelled_nodes.tags` keeps precisely so vendor content stays
    visible -- all three with `defects` empty.
    """
    if tag.startswith("{"):
        return tag[1:].rsplit("}", 1)[0]
    return ""


_WHITESPACE_RUN = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """`text` with leading and trailing whitespace stripped and internal runs collapsed to a single
    space.

    The rule that makes a value read out of an indented document and the same value read out of a
    one-line document the same string: no line break survives *this function*. `\\s` rather than a
    literal space set, because a tab, a carriage return and a line separator are all whitespace a
    serializer may emit and none of them is content.

    It is not, however, a rule about every value in a graph. `xml:space="preserve"` suppresses
    normalization for its subtree -- AUTOSAR declares the attribute and a reader may not quietly
    override it -- so a preserved value reaches a record unnormalized, which is why the graph
    schema's `text` type permits a line break and why every such value is listed in the graph's
    `defects`. A key is the one thing that is normalized unconditionally, because an identity
    carrying a line break would compare unequal to the very key it claims to be.

    It lives *here*, beside :func:`character_content`, rather than in `canonical.py` where the rest
    of the canonicalization does, for one reason: `entities.py` needs it too. Which of several
    `SHORT-NAME`s becomes an element's name has to be decided on the *normalized* spellings -- a rule
    reading raw text would let indentation alone change which name an element carries, and with it
    every key beneath that element -- and `canonical.py` imports `entities.py`, so the rule cannot
    live there without one of the two modules implementing it twice. `canonical.normalize_text`
    re-exports this one, so every existing caller and the name they all use are unchanged.
    """
    return _WHITESPACE_RUN.sub(" ", text).strip()


def character_content(element: Element) -> Optional[str]:
    """**All** of `element`'s character data, in document order, or `None` when it carries none.

    One function, because "what does this element say?" must have exactly one answer in this package.
    `element.text` alone is not that answer: an `ElementTree` node splits mixed content across its
    own `text`, each child's `text`, and each child's `tail`, so a `SHORT-NAME` written
    `Twin<X/>Extra` has `element.text == "Twin"` and the rest of what the document wrote hanging off
    the child. A reader taking the first fragment reads `Twin` -- into *both* the record and the key,
    so the two agree, no repair is detectable, and a second element genuinely named `Twin` collides
    with it into `duplicate_entities` with nothing anywhere to say the document spelled them
    differently. That is an identity eviction performed with a child element, and it is invisible by
    construction to any check that compares a derived value against the same derived value.

    So the capture is complete rather than partial: `itertext()` yields this element's own text, then
    every descendant's text and tail, in the order the document wrote them. Nothing is dropped, which
    means there is nothing dropped to report -- the repair-reporting predicates downstream compare
    *this* value against the key they emit, and can only stay honest if this value is the whole of
    what the document said.

    `None` rather than `""` when there is no character data at all, which is the graph's spelling of
    "the document states nothing here" and is distinct from an element that states an empty value.
    An element with children but no text of its own still says nothing unless one of those children
    left character data behind.
    """
    parts = list(element.itertext())
    if not parts and element.text is None:
        return None
    return "".join(parts)


def _declared_encoding(declaration: bytes) -> tuple[Optional[str], Optional[Location]]:
    """The encoding that an XML declaration names, and the place of the name if `expat` refuses it.

    `declaration` is the declaration and nothing after it, so this parser never meets the content of
    a document and needs none of the limits. An error in the declaration is left to :func:`_parse`.
    """
    names: list[Optional[str]] = [None]
    parser = expat.ParserCreate()
    parser.XmlDeclHandler = lambda version, encoding, standalone: names.append(encoding)
    try:
        # Said to be the end: a newer `expat` may put off a long declaration until more arrives. That
        # no element follows is an error, and it comes after the declaration.
        parser.Parse(declaration, True)
    except (expat.ExpatError, LookupError, ValueError):
        if parser.ErrorCode == _UNKNOWN_ENCODING:
            return names[-1], Location(parser.ErrorLineNumber, parser.ErrorColumnNumber)
    return names[-1], None


def _declared_codec(data: bytes) -> Optional[str]:
    """Python's name for the encoding that `data` declares, or `None` if there is none.

    Only for a declaration in ASCII bytes. A UTF-16 document that declares `utf8` contradicts
    itself, and must not be read as if it did not.
    """
    if not data.startswith((b"<?xml", codecs.BOM_UTF8 + b"<?xml")):
        return None
    # No `>` can stand inside a declaration, so the first one ends it.
    name, _ = _declared_encoding(data[: data.find(b">") + 1])
    if name is None:
        return None
    try:
        return codecs.lookup(name).name
    except LookupError:
        return None


def _without_invalid_utf_8(data: bytes, codec: Optional[str]) -> bytes:
    """What the parser gets: `data`, but for a document in UTF-8 that is not UTF-8.

    `expat` before 2.4.5 does not check UTF-8 in names. A Python of any version can have such a one,
    because it can be linked with the library of the operating system. The old parser drops the bad
    bytes from the name of an element, or Python fails on the name of a document type and removes
    all handlers, and then the entities are expanded. So such a parser gets the document up to the
    first bad byte, and there a byte that it refuses everywhere. An error before it is still found.
    """
    if expat.version_info >= (2, 4, 5):
        return data
    if codec not in _UTF_8_CODECS and (
        codec is not None or b"\0" in data[:2] or data.startswith(_UTF_16_MARKS)
    ):
        return data
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as error:
        return data[: error.start] + b"\xff"
    return data


def _foreign_encoding(data: bytes) -> Optional[Location]:
    """Where a document in UTF-32 or EBCDIC declares an encoding that `expat` refuses, or `None`."""
    for codec in _FOREIGN_CODECS:
        text = data[:_FOREIGN_DECLARATION_BYTES].decode(codec, "replace")
        if text.startswith(("<?xml", "\ufeff<?xml")):
            declaration = text[: text.find(">") + 1].lstrip("\ufeff")
            _, refused_at = _declared_encoding(declaration.encode("ascii", "replace"))
            if refused_at is not None:
                return refused_at
    return None


def _unsupported_encoding(location: Location) -> LoadError:
    # The name of the encoding is text from the document, so the message does not repeat it.
    return LoadError(
        REASON_FILE_UNREADABLE,
        "the encoding that the document declares is not supported; a document that is "
        "saved as UTF-8 and declares UTF-8 can be read",
        location,
    )


def _parse(
    data: bytes, *, max_depth: int, max_elements: int, require_root: Optional[str]
) -> _DocumentBuilder:
    """Drive `expat` with every hardening handler installed, and return the populated builder."""
    codec = _declared_codec(data)
    # An encoding given here overrides the declared one. `None` leaves the choice to `expat`.
    parser = expat.ParserCreate(
        "UTF-8" if codec in _UTF_8_CODECS else None, namespace_separator="}"
    )
    builder = _DocumentBuilder(
        parser, max_depth=max_depth, max_elements=max_elements, require_root=require_root
    )
    parser.buffer_text = True
    parser.StartElementHandler = builder.start_element
    parser.EndElementHandler = builder.end_element
    parser.CharacterDataHandler = builder.character_data
    # The three doors a document type declaration opens, all closed. `EntityDeclHandler` fires on the
    # declaration and therefore strictly before any reference to it could be expanded, which is what
    # makes the entity-expansion refusals cost nothing; `EndDoctypeDeclHandler` catches a subset that
    # declared no entity at all, so "no DTD" holds even for the harmless-looking ones.
    parser.StartDoctypeDeclHandler = builder.start_doctype
    parser.EndDoctypeDeclHandler = builder.end_doctype
    parser.EntityDeclHandler = builder.entity_declaration
    parser.ExternalEntityRefHandler = builder.external_entity_reference
    # `namespace_separator` makes expat *consume* the declarations, so they exist nowhere in the tree
    # afterwards. Collected here because a prefixed attribute value cannot be resolved without them.
    parser.StartNamespaceDeclHandler = builder.start_namespace_declaration
    try:
        parser.Parse(_without_invalid_utf_8(data, codec), True)
    except (expat.ExpatError, LookupError, ValueError) as error:
        if parser.ErrorCode == _UNKNOWN_ENCODING:
            raise _unsupported_encoding(
                Location(parser.ErrorLineNumber, parser.ErrorColumnNumber)
            ) from None
        if not isinstance(error, expat.ExpatError):
            raise  # A bug in one of the handlers above.
        stopped_at = Location(error.lineno, error.offset)
        if codec in _SHIFT_BYTES and data.startswith(_SHIFT_BYTES[codec], parser.ErrorByteIndex):
            raise _unsupported_encoding(stopped_at) from None
        foreign = _foreign_encoding(data)
        if foreign is not None:
            raise _unsupported_encoding(foreign) from None
        # `from None`: the refusal is stated in this module's words, and chaining the parser's own
        # message would carry text this project never wrote into every traceback that touches it.
        raise LoadError(
            REASON_NOT_WELL_FORMED,
            "the document is not well-formed XML",
            stopped_at,
            builder.open_path,
        ) from None
    if builder.root is None:
        raise LoadError(
            REASON_NOT_WELL_FORMED, "the document contains no element", builder._location()
        )
    return builder


class _DocumentBuilder:
    """`expat` handlers that build an `ElementTree` and enforce the limits as they go.

    Enforcing during the parse rather than after it is the whole point: a document is refused at the
    element that breaches a limit, so the memory the limit protects is never allocated.
    """

    def __init__(
        self,
        parser: expat.XMLParserType,
        *,
        max_depth: int,
        max_elements: int,
        require_root: Optional[str],
    ) -> None:
        self._parser = parser
        self._max_depth = max_depth
        self._max_elements = max_elements
        self._require_root = require_root
        self.root: Optional[Element] = None
        self.element_count = 0
        self.deepest = 0
        self.locations: dict[str, Location] = {}
        #: Keyed by identity -- an `Element` is hashable and compares by identity -- so the node a
        #: caller holds maps to exactly the path recorded for it.
        self.element_paths: dict[Element, str] = {}
        #: Prefix -> URI, the default namespace under the empty prefix. First declaration wins,
        #: which keeps the outermost binding -- the one that covers most of the document -- rather
        #: than letting a subtree's rebinding overwrite it for every value outside that subtree.
        #:
        #: It is a flat map and therefore an approximation, stated here rather than defended: a
        #: prefix rebound in a nested subtree resolves to the outer URI for the whole document, so a
        #: document that rebinds *and* uses the prefix in a QName-valued position (`xsi:type`, an
        #: identity-constraint field) can be judged against the wrong binding. The consumer is
        #: `schema_validation`, and `iter_errors` takes one map for a whole document, so there is
        #: nowhere a scoped map could be handed to it. AUTOSAR R22-11 declares no `xsd:QName` type
        #: and no `key`/`keyref`/`unique`, so no verdict against it can turn on this today; a later
        #: release or another schema need not stay that way.
        self.namespaces: dict[str, str] = {}
        self._open: list[Element] = []
        #: One entry per open level, plus a sentinel for "outside the root": the number of siblings
        #: seen so far at that level, per local name, which is what makes the positional index in a
        #: structural path 1-based and stable.
        self._sibling_counts: list[dict[str, int]] = [{}]
        self._paths: list[str] = [""]

    # -- limits ------------------------------------------------------------

    def start_element(self, qualified_name: str, attributes: dict[str, str]) -> None:
        self.element_count += 1
        if self.element_count > self._max_elements:
            raise LoadError(
                REASON_TOO_MANY_ELEMENTS,
                f"the document holds more than {self._max_elements} elements",
                self._location(),
            )
        depth = len(self._open) + 1
        if depth > self._max_depth:
            raise LoadError(
                REASON_NESTING_TOO_DEEP,
                f"the document nests deeper than {self._max_depth} levels",
                self._location(),
            )

        tag = _expat_tag(qualified_name)
        name = local_name(tag)
        if self.root is None and self._require_root is not None and name != self._require_root:
            # Addressed by the element that is actually there: it is the document's first element, so
            # its structural path is `/<name>[1]` by the same numbering rule `start_element` applies
            # a few lines below. Stated here rather than read from `self._paths`, which does not yet
            # hold it -- the refusal happens before the element is recorded, deliberately, so that a
            # document with a wrong root leaves no half-built tree behind.
            raise LoadError(
                REASON_UNEXPECTED_ROOT_ELEMENT,
                f"the document's root element is {name!r}, not {self._require_root!r}",
                self._location(),
                f"/{name}[1]",
            )

        # Attribute names go through `_expat_tag` for the same reason the tag does: expat spells a
        # namespaced attribute `uri}local`, which is not an `ElementTree` key at all -- a validator
        # handed one sees a stray attribute rather than `xsi:schemaLocation`, and reports a
        # schema-valid document as invalid.
        element = Element(tag, {_expat_tag(key): value for key, value in attributes.items()})
        index = self._sibling_counts[-1].get(name, 0) + 1
        self._sibling_counts[-1][name] = index
        structural_path = f"{self._paths[-1]}/{name}[{index}]"
        self.locations[structural_path] = self._location()
        self.element_paths[element] = structural_path

        if self.root is None:
            self.root = element
        else:
            self._open[-1].append(element)
        self._open.append(element)
        self._paths.append(structural_path)
        self._sibling_counts.append({})
        self.deepest = max(self.deepest, depth)

    def end_element(self, qualified_name: str) -> None:
        self._open.pop()
        self._paths.pop()
        self._sibling_counts.pop()

    def start_namespace_declaration(self, prefix: Optional[str], uri: str) -> None:
        """One `xmlns` declaration. `prefix` is `None` for the default namespace."""
        key = prefix or ""
        if key not in self.namespaces:
            self.namespaces[key] = uri

    def character_data(self, data: str) -> None:
        if not self._open:
            return
        element = self._open[-1]
        if len(element) == 0:
            element.text = (element.text or "") + data
        else:
            last = element[-1]
            last.tail = (last.tail or "") + data

    # -- the document type declaration, in all three of its forms ----------

    def start_doctype(
        self,
        doctype_name: str,
        system_id: Optional[str],
        public_id: Optional[str],
        has_internal_subset: int,
    ) -> None:
        if system_id is not None or public_id is not None:
            raise LoadError(
                REASON_EXTERNAL_REFERENCE_REFUSED,
                "the document declares an external document type definition",
                self._location(),
            )

    def end_doctype(self) -> None:
        # Reached only when the internal subset declared no entity -- an entity declaration refuses
        # first. A DTD-free document never reaches this handler at all.
        raise LoadError(
            REASON_DOCTYPE_NOT_PERMITTED,
            "the document carries a document type declaration",
            self._location(),
        )

    def entity_declaration(
        self,
        entity_name: str,
        is_parameter_entity: int,
        value: Optional[str],
        base: Optional[str],
        system_id: Optional[str],
        public_id: Optional[str],
        notation_name: Optional[str],
    ) -> None:
        if system_id is not None or public_id is not None:
            raise LoadError(
                REASON_EXTERNAL_REFERENCE_REFUSED,
                "the document declares an external entity",
                self._location(),
            )
        raise LoadError(
            REASON_ENTITY_DECLARATION_REFUSED,
            "the document declares an entity, and no entity declaration is permitted",
            self._location(),
        )

    def external_entity_reference(
        self,
        context: Optional[str],
        base: Optional[str],
        system_id: Optional[str],
        public_id: Optional[str],
    ) -> int:
        # Installed even though `entity_declaration` refuses first: an unset handler would leave the
        # "no filesystem, no network" guarantee resting on a library default rather than on this
        # module, and defaults change between versions.
        raise LoadError(
            REASON_EXTERNAL_REFERENCE_REFUSED,
            "the document references an external entity",
            self._location(),
        )

    # -- helpers -----------------------------------------------------------

    @property
    def open_path(self) -> Optional[str]:
        """The structural path of the innermost element still open, or `None` outside the root.

        What a refusal raised *during* the parse is addressed by. `None` is the honest answer for a
        document whose first token is already malformed: there is no element to name, and naming the
        root the document was required to have would invent an address for something that is not
        there.
        """
        return self._paths[-1] or None

    def _location(self) -> Location:
        """Where the parser is now.

        Called from :func:`_parse` as well as from this class -- same-module private access, as
        elsewhere in this tree. A public one-line wrapper would be two names for one accessor, and
        every caller of both is in this file.
        """
        return Location(self._parser.CurrentLineNumber, self._parser.CurrentColumnNumber)


def _expat_tag(qualified_name: str) -> str:
    """`expat`'s `uri}local` spelling turned into `ElementTree`'s `{uri}local`.

    The parser is created with `namespace_separator="}"` -- the same choice `ElementTree` itself
    makes -- so a namespaced name arrives with the separator already in place and only needs the
    opening brace; an unnamespaced one arrives bare and is left alone.
    """
    return "{" + qualified_name if "}" in qualified_name else qualified_name
