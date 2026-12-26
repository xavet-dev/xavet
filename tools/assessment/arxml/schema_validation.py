"""A validation *policy*, not a validator call.

This module answers one question -- "is this document well formed against the official schema the
operator named?" -- with one of three values: `valid`, `invalid` or `blocked`. It reads nothing into
a graph and judges nothing semantically; schema validity is a property of the bytes, and a
schema-valid document is not a correct one.

Five decisions carry the module, and in each of them the obvious implementation is wrong in a way a
green test suite would not show.

**`blocked` is an answer, not an exception.** Nothing here raises for a configuration it cannot
satisfy. A missing schema, a missing validator, an import closure that would not resolve and a
document the hardened loader refused are all *recorded* outcomes, because "we tried and could not"
is the evidence the gate model acts on and a silent skip is what the roadmap forbids. The
consequence -- cap the claim, block the dependent tests -- belongs to the gate, not here.

**`blocked` is not the answer for a document one *can* conclude about.** The hardened loader refuses
nine ways, and two of them -- a document that is not well-formed XML, and one whose root element is
not `AUTOSAR` -- are not statements that the check could not be performed. They are statements that
the document is not a valid AUTOSAR document, which is exactly what `invalid` means, so they are
reported as the `document-not-well-formed` violation kind rather than as `blocked` (see
:data:`RECLASSIFIED_LOAD_REASONS`). The other seven -- the five untrusted-input limits, a document
type declaration, and a file that could not be read at all -- stay `blocked`: about those, nothing
is known.

**Three of the four blocked reasons are run-scoped and one is not.** `schema-unavailable`,
`validator-unavailable` and `schema-incomplete` describe the schema side of a run and therefore reach
every document in it; `document-unreadable` describes one document's bytes. `schema-incomplete` has
one per-document sense as well -- a validator that fails part-way through a document it was built
for -- and that run carries a `detail` saying so, because the reason alone would send an operator to
inspect a schema directory already known to have resolved. Without that fourth
reason a run whose schema is fine but whose second document is refused by the byte or depth limit
would have no representable outcome for that document, and every consumer downstream -- the record,
the CLI's worst-outcome exit code -- would have nothing to report.

**A validator's message may never reach a finding.** Validators report a violation by quoting the
schema: *"value doesn't match any pattern of ['[A-Za-z][A-Za-z0-9_]*']"*. That text is licensed
content, and a finding travels into reports and evidence bundles. So the message is read exactly
once, here, as the *input* to :func:`classify_violation_kind`, and is never stored, never chained
into an exception and never returned. What comes out is one of nine kinds in this project's own
words, chosen so that none of them needs the schema quoted to be actionable, plus `unclassified` for
the phrasing no mapping anticipated -- carrying a path and a location and no message at all.

**One distinction the message cannot make is made structurally instead.** A child written out of
order and a child the parent forbids are the same sentence to `xmlschema`, and the clause that
looks like a discriminator is not one (see :func:`classify_children_violation`). Rather than guess
-- and record "the schema permits no such element" of an element that only needs moving, which is a
mistranslation dressed as a classification -- that pair is decided by asking the parent's own
content model whether it declares such a child and still has room for one. The schema is read there
exactly as the message is read here: to answer, not to keep.

**The validator's *second* voice is silenced, not just its first.** A library speaks through
`warnings.warn` and through `logging` as well as through errors and exceptions, and Python writes
both straight to stderr by default -- the warnings handler directly, log records through
`logging.lastResort` when nothing configured a handler -- without passing through any code this
project wrote, so a `catch` around the call closes nothing. `xmlschema` interpolates schema objects
into several of those messages (*"Maybe a not equivalent type table between elements {0!r} and
{1!r}"*, *"Import of namespace {!r} from {!r} failed"*), which is the licensed content this module
exists to keep out of output. Both places that let the library run -- building the schema and
iterating a document -- therefore run inside :func:`_validator_warnings_silenced`, where warnings are
dropped rather than recorded and the library's logger gets a `NullHandler` with propagation off:
there is nowhere either of them could be written that this policy would allow. That function names
the one case it deliberately leaves open.

**A violation is addressed structurally.** M3B-1a has no notion of an AUTOSAR entity (that is
M3B-1b's normalized reading), so a violation is located by *where it is written*: the chain of local
tag names with a 1-based positional index at each level, plus the line and column the hardened loader
recorded while parsing. The address is derived from the element the validator failed on rather than
from any path string the validator produced, because an unindexed path cannot distinguish two
same-named siblings and because a path this module built is a path this module can keep honest.

**The document the validator sees is the document the loader vetted.** `iter_errors` is driven over
the tree :mod:`tools.assessment.arxml.loading` already built, not over the file path -- so the byte,
depth, element, entity and external-reference limits actually protect the validation instead of
being bypassed by the library's own second read of the same file, and so the elements the validator
reports on are the very objects whose positions were recorded.

The validator itself arrives as the optional `xsd` extra and is imported **inside** the factory that
needs it. `tools.assessment.arxml` must stay importable without it: CI has neither the schema nor the
validator, which is exactly what makes the `blocked` path exercised on every run rather than on none.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import warnings
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Union
from xml.etree.ElementTree import Element

from tools.assessment import _filesystem
from tools.assessment.arxml import loading, schema_source
from tools.assessment.arxml.schema_source import SchemaSource

#: The three-valued answer this module exists to produce.
OUTCOME_VALID = "valid"
OUTCOME_INVALID = "invalid"
OUTCOME_BLOCKED = "blocked"

#: Closed, and public because it *is* the contract: an outcome outside this set is not one a caller
#: may build, and :class:`SchemaValidation` refuses to carry one.
VALIDATION_OUTCOMES = frozenset({OUTCOME_VALID, OUTCOME_INVALID, OUTCOME_BLOCKED})

#: Run-scoped: no schema directory resolved, or no entry, release or source label was declared.
#: Re-exported from `schema_source` rather than restated, so the two modules cannot drift into
#: spelling the same reason differently.
REASON_SCHEMA_UNAVAILABLE = schema_source.REASON_SCHEMA_UNAVAILABLE

#: The import closure could not be resolved inside the schema directory, the closure that *was*
#: resolved is not one the validator can assemble into a schema, or the validator failed part-way
#: through a document it was assembled for. Run-scoped in the first two senses and per document in
#: the third, which is why a run that hits the third carries a `detail` and no `reason` -- the words
#: are the same for every document, but the outcome is not.
REASON_SCHEMA_INCOMPLETE = schema_source.REASON_SCHEMA_INCOMPLETE

#: Run-scoped: the optional `xsd` extra is not installed, so nothing can validate. Indistinguishable
#: from a missing schema in its consequence -- the check could not be performed -- which is why both
#: are `blocked` and only the reason differs.
REASON_VALIDATOR_UNAVAILABLE = "validator-unavailable"

#: Document-scoped: the hardened loader refused these bytes and nothing may be concluded from them.
#: Seven of the loader's nine fine-grained refusals collapse into this single reason -- the five
#: untrusted-input limits, the document type declaration, and a file that could not be read at all.
#: *Why* it could not be read is a detail of the refusal, carried on
#: :attr:`SchemaValidation.detail` for an operator reading console output and deliberately never
#: recorded, rather than a finding about the document's conformance.
REASON_DOCUMENT_UNREADABLE = "document-unreadable"

#: The two loader refusals that are **not** `blocked`. `blocked` means "the check could not be
#: performed, so nothing may be concluded"; about a document that is not well-formed XML, or whose
#: root element is not `AUTOSAR`, a conclusion *can* be drawn -- it is not a valid AUTOSAR document
#: -- and answering `blocked` would under-report a real defect in an assessed party's export as
#: "unknown" while sending an operator to look for a size or depth problem. Both are therefore the
#: `invalid` outcome carrying the `document-not-well-formed` violation kind, which is one of the nine
#: this milestone advertises and would otherwise be unreachable from any real input.
#:
#: Both keep their loader semantics: the refusal is still complete, no partial tree is returned, and
#: nothing the parser wrote reaches the violation -- the kind, the structural address and the
#: position are this module's and the loader's own.
RECLASSIFIED_LOAD_REASONS = frozenset(
    {loading.REASON_NOT_WELL_FORMED, loading.REASON_UNEXPECTED_ROOT_ELEMENT}
)

#: The closed set. Four, and it stays four: a fifth reason would have to be encoded in the committed
#: schemas, in the record and in the CLI's exit reporting, so a new one is a deliberate contract
#: change rather than a convenience.
BLOCKED_REASONS = frozenset(
    {
        REASON_SCHEMA_UNAVAILABLE,
        REASON_VALIDATOR_UNAVAILABLE,
        REASON_SCHEMA_INCOMPLETE,
        REASON_DOCUMENT_UNREADABLE,
    }
)

#: The run-scoped subset of the above: a reason that applies to every document in a run because it
#: describes the schema side of it.
RUN_SCOPED_REASONS = frozenset(
    {REASON_SCHEMA_UNAVAILABLE, REASON_VALIDATOR_UNAVAILABLE, REASON_SCHEMA_INCOMPLETE}
)

#: The oldest `xmlschema` this project supports, as `(major, minor)`, and the same floor
#: `pyproject.toml`'s `xsd` extra declares -- `test_packaging.py` pins the two together so they
#: cannot drift.
#:
#: Not a guess and not the library's own supported range: on 2.5.1 and 3.2.0, building the operator's
#: real AUTOSAR R22-11 closure and validating *any* document against it raises out of the library's
#: model-depth check, so every document comes back `blocked` and the milestone's whole `valid` /
#: `invalid` capability is silently absent. On 3.3.0 and every release since, both reference
#: documents reproduce the recorded verdict exactly (39 and 4 violations). A floor that admits the
#: broken range is worse than no floor: the failure is not an error the operator can read, it is a
#: run that answers `blocked` forever.
MINIMUM_XMLSCHEMA_VERSION = (3, 3)

#: XAVET's own vocabulary for what a validator found. Nine values, each phrased so that acting on it
#: needs no quotation of the schema.
KIND_ELEMENT_NOT_PERMITTED_HERE = "element-not-permitted-here"
KIND_REQUIRED_ELEMENT_MISSING = "required-element-missing"
KIND_ATTRIBUTE_NOT_PERMITTED = "attribute-not-permitted"
KIND_REQUIRED_ATTRIBUTE_MISSING = "required-attribute-missing"
KIND_VALUE_NOT_PERMITTED = "value-not-permitted"
KIND_WRONG_ELEMENT_ORDER = "wrong-element-order"
KIND_UNRESOLVED_REFERENCE = "unresolved-reference"
KIND_DOCUMENT_NOT_WELL_FORMED = "document-not-well-formed"

#: The honest gap. A validator will eventually report something this mapping did not anticipate, and
#: inventing a tenth kind at that moment would be worse than admitting it: `unclassified` carries the
#: path and the location and no message, which is exactly as much as is known.
KIND_UNCLASSIFIED = "unclassified"

VIOLATION_KINDS = frozenset(
    {
        KIND_ELEMENT_NOT_PERMITTED_HERE,
        KIND_REQUIRED_ELEMENT_MISSING,
        KIND_ATTRIBUTE_NOT_PERMITTED,
        KIND_REQUIRED_ATTRIBUTE_MISSING,
        KIND_VALUE_NOT_PERMITTED,
        KIND_WRONG_ELEMENT_ORDER,
        KIND_UNRESOLVED_REFERENCE,
        KIND_DOCUMENT_NOT_WELL_FORMED,
        KIND_UNCLASSIFIED,
    }
)

#: How a validator's own phrasing is turned into one of the nine kinds, in order: the first pattern
#: that matches wins, and anything that matches none is `unclassified`.
#:
#: The phrasings are real -- captured from `xmlschema` 4.2.0 driving this repository's own fixture
#: schemas -- rather than imagined, because a classifier tested only against its author's guesses
#: classifies nothing. That capture is also this table's limit: another version of the library, or
#: another library, will phrase something the way none of these patterns expects, and the answer then
#: is `unclassified` -- a path and a location and no message. That is a gap admitted rather than a
#: mistranslation, which is the whole reason the tenth value exists.
#:
#: Order carries meaning in four places, and each is a case where a later pattern would otherwise
#: swallow an earlier one:
#:
#: * an out-of-order child and a forbidden child are both reported as an "unexpected child", and
#:   **the text does not tell them apart**. `xmlschema` 4.2.0 appends `Tag 'X' expected.` when the
#:   content model still has a determinate next expectation at that position and omits it when the
#:   model has run past the offending child -- which cuts across the distinction rather than along
#:   it: `<a/><c/><b/>` (out of order) gets the bare phrasing and `<a/><b/><c/><z/>` (forbidden) gets
#:   it too, while `<c/><a/>` (out of order) and `<a/><z/><c/>` (forbidden) both name a tag. So this
#:   table answers `unclassified` for the whole phrasing and the distinction is drawn structurally
#:   instead, by :func:`classify_children_violation`, from the parent's own content model. The
#:   pattern is kept and mapped explicitly rather than deleted, so that a later pattern cannot
#:   quietly claim the phrasing;
#: * a missing required attribute mentions "attribute" and a forbidden attribute mentions "not
#:   allowed", so the missing case is tested before the forbidden one;
#: * an unresolved identity-constraint reference is phrased as a *value* not being found, so it is
#:   tested before the value-facet patterns that would otherwise claim it;
#: * a *duplicated* identity-constraint value is phrased in the same identity-constraint vocabulary
#:   as an unresolved one, so it is tested first and answered `unclassified`. A duplicate key is not
#:   an unresolved reference and none of the other eight kinds describes it either; naming it as one
#:   of them would be a mistranslation dressed as a classification, and this vocabulary is closed
#:   until a milestone decides to open it.
#:
#: The matched text is never retained. It is read here and discarded; what leaves this module is the
#: kind alone.
_KIND_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"is not complete", re.I | re.S), KIND_REQUIRED_ELEMENT_MISSING),
    (re.compile(r"unexpected child", re.I | re.S), KIND_UNCLASSIFIED),
    (
        re.compile(
            r"not allowed here|is not an element of the schema|element[^.]*is not allowed",
            re.I | re.S,
        ),
        KIND_ELEMENT_NOT_PERMITTED_HERE,
    ),
    (
        re.compile(r"missing required attribute|attribute[^.]*is required", re.I | re.S),
        KIND_REQUIRED_ATTRIBUTE_MISSING,
    ),
    (
        re.compile(
            r"attribute[^.]*not allowed|not allowed for element|unexpected attribute", re.I | re.S
        ),
        KIND_ATTRIBUTE_NOT_PERMITTED,
    ),
    (re.compile(r"duplicated value", re.I | re.S), KIND_UNCLASSIFIED),
    (
        re.compile(
            r"not found for xsdkey|keyref|identity constraint|unresolved",
            re.I | re.S,
        ),
        KIND_UNRESOLVED_REFERENCE,
    ),
    (
        re.compile(r"not well[- ]formed|mismatched tag|syntax error", re.I | re.S),
        KIND_DOCUMENT_NOT_WELL_FORMED,
    ),
    (
        re.compile(
            r"does not match|doesn't match|not an element of the set|invalid value"
            r"|is not valid|failed validating",
            re.I | re.S,
        ),
        KIND_VALUE_NOT_PERMITTED,
    ),
)


class ValidatorUnavailable(Exception):
    """The optional `xsd` extra is not installed, so no validation can be performed.

    Raised by a validator factory and turned into `blocked` / `validator-unavailable` by
    :func:`validate_documents` -- never propagated to a caller, who has no way to classify it and
    every reason to be told the outcome instead.
    """


class SchemaNotBuildable(Exception):
    """The resolved closure is not one the validator can assemble into a schema.

    Distinct from :class:`ValidatorUnavailable` because the validator is present and working; the
    schema is what is at fault. Reported as `blocked` / `schema-incomplete`, which keeps the reason
    set closed at four and keeps the operator's declared release in the record.
    """


@dataclass(frozen=True)
class SchemaViolation:
    """One violation, in this project's words.

    Three fields and deliberately no fourth: `path` is the structural address of the element,
    `location` is where it is written, and `kind` is one of :data:`VIOLATION_KINDS`. A `message`
    field is the one thing that must never exist here, because the only text available to fill it
    with is the validator's, and the validator's text quotes the schema.

    `path` is `None` only for a violation about the document *as a whole*: a document that is not
    well-formed XML may have no element to address at all, and its first malformed token can come
    before any element is open. Naming the root such a document was required to have would invent an
    address for something that is not there, so the honest answer is no address and a position --
    `location` is populated in every case.
    """

    path: Optional[str]
    kind: str
    location: loading.Location

    def __post_init__(self) -> None:
        if self.kind not in VIOLATION_KINDS:
            raise ValueError(f"unknown violation kind: {self.kind!r}")
        if self.path is None and self.kind != KIND_DOCUMENT_NOT_WELL_FORMED:
            raise ValueError(
                "only a violation about the whole document goes without a structural address, and "
                f"{self.kind!r} is a violation about an element"
            )


@dataclass(frozen=True)
class SchemaValidation:
    """One document's outcome, with its invariants enforced where the value is built.

    Held here rather than checked downstream so that a contradictory outcome is *unrepresentable*
    rather than merely rejected by a schema at the end of a run: `reason` is non-null exactly when
    the outcome is `blocked`; `schema` is `None` only for `schema-unavailable`; a `valid` or
    `invalid` verdict always names a release, because `valid` means *valid against the release the
    operator declared* and nothing weaker may wear that word; and violations exist exactly where the
    outcome is `invalid`.

    `document_digest` is `None` only where there were no bytes to hash -- a document that could not
    be opened at all. Every other blocked document carries its digest, because the assessor must
    know *which* document went unchecked.

    `detail` is the document-scoped counterpart of :attr:`ValidationRun.detail`: the loader's own
    words for *which* refusal blocked this document, so that a missing file is not reported to an
    operator as a breach of the untrusted-input limits. It is written for a terminal and is
    deliberately **not** part of :func:`to_mapping`, and therefore reaches no record: the blocked
    *reason* is the recorded classification, and a per-document sentence in a committed artifact
    would be a second, finer vocabulary nothing downstream is built to read. Like every other detail
    in this package it names no path on the operator's machine and no text a validator wrote.
    """

    outcome: str
    reason: Optional[str]
    schema: Optional[SchemaSource]
    document_digest: Optional[str]
    violations: tuple[SchemaViolation, ...] = ()
    detail: Optional[str] = None

    def __post_init__(self) -> None:
        if self.outcome not in VALIDATION_OUTCOMES:
            raise ValueError(f"unknown validation outcome: {self.outcome!r}")
        if self.outcome == OUTCOME_BLOCKED:
            if self.reason not in BLOCKED_REASONS:
                raise ValueError(f"a blocked outcome needs a known reason, not {self.reason!r}")
        elif self.reason is not None:
            raise ValueError(
                f"a {self.outcome!r} outcome carries no reason, but has {self.reason!r}"
            )
        if (self.schema is None) != (self.reason == REASON_SCHEMA_UNAVAILABLE):
            raise ValueError(
                "the schema block is absent exactly when the reason is "
                f"{REASON_SCHEMA_UNAVAILABLE!r}"
            )
        if self.outcome in (OUTCOME_VALID, OUTCOME_INVALID) and not (
            self.schema is not None and self.schema.release.strip()
        ):
            raise ValueError("a verdict must name the release it was reached against")
        if (self.outcome == OUTCOME_INVALID) != bool(self.violations):
            raise ValueError("violations are carried exactly by an invalid outcome")
        if self.document_digest is None and self.outcome != OUTCOME_BLOCKED:
            raise ValueError("only a blocked document may go without a digest")


@dataclass(frozen=True)
class ValidatorIdentity:
    """Which validator produced a run's verdicts, by name and version.

    Recorded because the verdict demonstrably varies across the range this project accepts: the
    `xsd` extra declares `xmlschema>=3.3,<5`, and on 2.5.1 and 3.2.0 the AUTOSAR closure defeated the
    library's own model-depth check and *every* document came back `blocked`
    (:data:`MINIMUM_XMLSCHEMA_VERSION` is the floor that fact bought). A record whose digests pin the
    document and the whole schema closure but not the thing that read them cannot be used to
    reproduce its own verdict, which is what the milestone claims of it.

    Two public strings and nothing else. A library's name and version are its own published
    identifiers -- they are not read out of a schema and are not the validator's *message* -- so
    unlike everything else the library says, these are safe to commit.
    """

    name: str
    version: str


#: What :func:`describe_validator` reports when a validator's library declares no `__version__`.
#: Recorded rather than refused: an unrecognisable version is a fact about a dependency's packaging,
#: and turning a working validator into a blocked run over it would be the same mistake
#: :func:`_refuse_an_unsupported_validator` deliberately avoids for an unparseable version string.
UNKNOWN_VALIDATOR_VERSION = "unknown"

#: What :func:`describe_validator` reports when a validator's class declares no importable root
#: package -- a class defined in `__main__` or built dynamically has an empty `__module__`, and the
#: record schema's `non_empty_string` would refuse it. Its own constant rather than a reuse of
#: :data:`UNKNOWN_VALIDATOR_VERSION`: the two happen to share a value, which is exactly what would
#: let one of them be renamed or re-worded while the other silently went on borrowing it.
UNKNOWN_VALIDATOR_NAME = "unknown"


def describe_validator(validator: Any) -> ValidatorIdentity:
    """The library `validator` came from, by its own name and `__version__`.

    Derived from the built object rather than from the factory that was asked for one, because the
    factory is an injected seam: what a record must name is whatever actually read the documents,
    including a caller's own wrapper or a test double standing in for a library. The name is the root
    package of the validator's class -- `xmlschema.validators.schemas.XMLSchema10` is `xmlschema` --
    which is the identifier a reader would `pip install` to reproduce the run.
    """
    name = type(validator).__module__.split(".")[0] or UNKNOWN_VALIDATOR_NAME
    module = sys.modules.get(name)
    version = str(getattr(module, "__version__", "") or "").strip()
    return ValidatorIdentity(name=name, version=version or UNKNOWN_VALIDATOR_VERSION)


def validator_to_mapping(validator: ValidatorIdentity) -> dict[str, Any]:
    """`validator` as the `validator` block the record schema describes."""
    return {"name": validator.name, "version": validator.version}


@dataclass(frozen=True)
class ValidationRun:
    """One run: several documents, one schema.

    A record is the result of a single run against a single schema, so the schema block lives here
    and every document points at the same object. Letting documents disagree about which schema
    validated them would make the aggregate meaningless.

    `documents` is keyed by the path **as the caller gave it**; turning that into the repo-relative
    key a committed record uses is task 5's job, because only the record knows what it is relative
    to. `detail` is written in this project's own words -- it names a missing option, an environment
    variable or a closure member relative to the schema directory, and never a validator's message,
    a fragment of a schema or an absolute path on the operator's machine.

    `detail` without a `reason` is legal and means one specific thing: the run's schema side was
    sound and the validator failed on individual documents (see :func:`_validator_failure_detail`).
    Every other `detail` accompanies the run-scoped `reason` it explains.

    `validator` names what actually read the documents, and is `None` exactly when no validator was
    ever built -- every run-scoped `blocked` reason. A verdict without it would be a verdict nobody
    could reproduce (see :class:`ValidatorIdentity`).
    """

    schema: Optional[SchemaSource]
    reason: Optional[str]
    detail: Optional[str]
    documents: Mapping[str, SchemaValidation] = field(default_factory=dict)
    validator: Optional[ValidatorIdentity] = None

    def __post_init__(self) -> None:
        if self.validator is None and any(
            validation.outcome != OUTCOME_BLOCKED for validation in self.documents.values()
        ):
            raise ValueError("a verdict must name the validator that reached it")


def default_validator_factory(schema_path: Union[str, Path]) -> Any:
    """Build a validator for `schema_path`, importing the optional extra only now.

    The import is function-local on purpose: a module-level one would make `tools.assessment.arxml`
    -- and therefore every consumer of it -- fail to import wherever the `xsd` extra is not
    installed, which is precisely the environment in which the `blocked` outcome has to stay honest.

    Neither failure is allowed to escape as itself. A missing library becomes
    :class:`ValidatorUnavailable` and a schema the library cannot assemble becomes
    :class:`SchemaNotBuildable`, both of which :func:`validate_documents` turns into a recorded
    outcome. The original exception is deliberately not chained: its text is written by the library
    and can quote the schema it was reading.

    `allow="local"` and `defuse="always"` are passed rather than left to the library's defaults.
    Both properties are ones this project asserts -- no resource is ever fetched over the network,
    and every document read is defused against entity attacks -- and the declared version range is
    wide enough that a default is exactly the wrong thing to rest them on. They also cover the step
    this project does not write: a candidate document's own `xsi:schemaLocation` hint cannot become
    an outbound request, whatever the installed version does with instance hints.

    An installed version below :data:`MINIMUM_XMLSCHEMA_VERSION` is refused *here*, as
    :class:`ValidatorUnavailable` naming the floor, rather than being left to fail later: on those
    releases the AUTOSAR closure defeats the library's own model-depth check and every document
    comes back `blocked`, which reads to an operator as a broken schema directory rather than as a
    validator they can upgrade.
    """
    try:
        import xmlschema
    except ImportError:
        raise ValidatorUnavailable(
            "the optional 'xsd' extra is not installed, so no document can be validated"
        ) from None
    _refuse_an_unsupported_validator(getattr(xmlschema, "__version__", ""))
    try:
        with _validator_warnings_silenced():
            return xmlschema.XMLSchema(str(schema_path), allow="local", defuse="always")
    except Exception:  # noqa: BLE001 -- the library's exceptions are not importable everywhere
        # Broad by necessity: the library's exception hierarchy is not importable in the
        # environments this module must also work in, and every failure here means the same thing --
        # the closure this project resolved is not one the validator can assemble.
        raise SchemaNotBuildable(
            "the resolved schema closure could not be assembled into a schema"
        ) from None


#: The logger `xmlschema` owns. Named as a string rather than reached through the library, because
#: this module must not import the validator to silence it: `logging.getLogger` on a name nothing has
#: imported yet creates an inert logger, and the settings below still apply once the library arrives.
VALIDATOR_LOGGER_NAME = "xmlschema"

#: Serializes the whole suppression boundary, because everything it adjusts is *process* state:
#: `warnings.filters` is a module-level list and the `xmlschema` logger is a single shared object.
#: Two threads inside :func:`_validator_warnings_silenced` without this would interleave their
#: save-and-restore pairs, and one of them restoring `propagate` or the caller's warning filters
#: while the other is still building or iterating would reopen the exact channel this module exists
#: to keep closed. Nothing in `tools/assessment/` starts a thread today, which is a fact about this
#: repository's current callers rather than a property this module can assert -- and a leak that
#: appears only when an embedding process validates on two threads is precisely the kind that no
#: test of the single-threaded path would show.
#:
#: Reentrant because the boundary genuinely nests: :func:`validate_documents` wraps the factory call
#: and :func:`default_validator_factory` wraps the schema build inside it.
_SUPPRESSION_LOCK = threading.RLock()

#: How many boundary entries are live on the thread holding :data:`_SUPPRESSION_LOCK`. Only the
#: outermost installs and restores, so a nested entry cannot restore the enclosing one's state early
#: and the restore happens exactly once. Read and written only under the lock.
_suppression_depth = 0


@contextmanager
def _validator_warnings_silenced() -> Iterator[None]:
    """Run a block with the validator's warnings *and* its log records dropped.

    A library speaks in two voices no `try` can intercept, and both of them quote the schema.

    `warnings.warn` is the first. Python's default handler writes to stderr directly, so a warning
    raised while building a schema or iterating a document reaches the CLI's output having passed
    through nothing this project wrote. `xmlschema` interpolates its own schema objects into several
    of those messages, which makes this the same boundary :func:`classify_violation_kind` is -- with
    no classification to perform, because a warning is not an answer about a document. Dropped rather
    than recorded (`simplefilter("ignore")`, not `record=True`): a recorded warning is licensed text
    held in a list, and there is no output, record or finding this policy would let it reach.
    `catch_warnings` restores the caller's filters on the way out, so a caller that wants to see its
    *own* warnings is unaffected outside this block.

    `logging` is the second, and it is closed here for the same reason rather than left as a latent
    hole. `xmlschema` owns a `logging.getLogger("xmlschema")`, and a process that never configured
    logging -- which is every run of this CLI -- routes its WARNING and above through
    `logging.lastResort` straight to stderr. No call on the build or validate path logs schema text
    in the versions this project supports today, so nothing leaks now; the point is that "today"
    is a fact about a dependency, not a property of this module, and a future release that starts
    logging a failed import would reopen a channel this policy claims to have closed. A
    `NullHandler` on that logger means `callHandlers` finds a handler and never falls back to
    `lastResort`; `propagate = False` keeps the records from reaching handlers configured higher up.
    Both are restored on the way out.

    Both of those are *process* state, which is the third thing this boundary has to get right:
    entries are serialized on :data:`_SUPPRESSION_LOCK` and counted on :data:`_suppression_depth`, so
    two threads cannot interleave their save-and-restore pairs and a nested entry cannot restore the
    enclosing one's state early. The cost is that concurrent validation is serialized while inside
    the boundary; the alternative is a suppression that silently stops suppressing whenever a caller
    validates on more than one thread.

    One case is deliberately **not** closed: a handler an embedding process attached to the
    `xmlschema` logger *itself*. Removing it would silently disable something code outside this
    project explicitly asked for, and this module is not the right place to overrule that. Nothing in
    XAVET attaches one, and the CLI configures no logging at all.
    """
    global _suppression_depth
    with _SUPPRESSION_LOCK, ExitStack() as installed:
        if _suppression_depth == 0:
            installed.enter_context(_suppression_installed())
        _suppression_depth += 1
        try:
            yield
        finally:
            _suppression_depth -= 1


@contextmanager
def _suppression_installed() -> Iterator[None]:
    """Install the suppression itself, once, for the outermost entry that asked for it.

    Split out from :func:`_validator_warnings_silenced` so that the two things being held -- the
    process state, and the reentrancy bookkeeping that decides who owns it -- are each stated once.
    Entered only under :data:`_SUPPRESSION_LOCK`.
    """
    logger = logging.getLogger(VALIDATOR_LOGGER_NAME)
    sink = logging.NullHandler()
    propagated = logger.propagate
    logger.addHandler(sink)
    logger.propagate = False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            yield
    finally:
        logger.removeHandler(sink)
        logger.propagate = propagated


def _refuse_an_unsupported_validator(raw_version: str) -> None:
    """Raise :class:`ValidatorUnavailable` when the installed library is below the declared floor.

    An unparseable version string is *accepted*: refusing on it would turn an unrecognised build of
    a working library into a blocked run, which is the failure this check exists to prevent rather
    than one to add. The message names the floor and the installed version -- both this project's
    own words and a public version number, never anything read out of a schema.
    """
    installed = _version_tuple(raw_version)
    if installed and installed < MINIMUM_XMLSCHEMA_VERSION:
        floor = ".".join(str(part) for part in MINIMUM_XMLSCHEMA_VERSION)
        raise ValidatorUnavailable(
            f"the installed 'xmlschema' {raw_version} is older than the {floor} this project "
            f"supports, on which the AUTOSAR schema exceeds the library's model-depth limit and "
            f"every document is blocked; upgrade it with pip install 'xmlschema>={floor},<5'"
        )


def _version_tuple(raw_version: str) -> tuple[int, ...]:
    """`(major, minor)` from a version string, or `()` when it is not one this can read."""
    parts: list[int] = []
    for chunk in str(raw_version).split(".")[: len(MINIMUM_XMLSCHEMA_VERSION)]:
        digits = re.match(r"\d+", chunk)
        if digits is None:
            return ()
        parts.append(int(digits.group()))
    return tuple(parts) if len(parts) == len(MINIMUM_XMLSCHEMA_VERSION) else ()


def classify_violation_kind(text: Optional[str]) -> str:
    """One of :data:`VIOLATION_KINDS` for a validator's own phrasing of a violation.

    The boundary. `text` is licensed content the moment a real schema is involved -- it quotes the
    constructs it was checking against -- so it is read here, matched, and dropped. Nothing derived
    from it but the returned kind leaves this module.
    """
    if not text:
        return KIND_UNCLASSIFIED
    for pattern, kind in _KIND_PATTERNS:
        if pattern.search(text):
            return kind
    return KIND_UNCLASSIFIED


def classify_children_violation(error: Any) -> Optional[str]:
    """`wrong-element-order` or `element-not-permitted-here` for a refused child, from *structure*.

    The one distinction in this vocabulary that a validator's sentence cannot make. `xmlschema`
    reports both an out-of-order child and a forbidden one as an "unexpected child", and the
    `Tag 'X' expected.` clause it sometimes appends tracks whether the content model still had a
    determinate next expectation -- not whether the offending child belongs in the parent at all.
    Classifying on that clause gets the two exactly backwards about as often as it gets them right,
    which is how three `DESC` elements that are merely *declared before* `CATEGORY` came to be
    recorded as elements the schema permits nowhere.

    So the question is put to the schema instead of to the sentence, in the vocabulary's own terms:

    * `element-not-permitted-here` -- *"an element appears where the schema permits no such
      element"*: the parent's content model declares no child of that tag at all, or declares one
      and the document has already written every occurrence the model allows, so no position in this
      parent would accept it;
    * `wrong-element-order` -- *"a permitted element appears out of the order the schema declares
      for its siblings"*: the model does declare such a child and still has room for one, so the
      element belongs in this parent and is written in the wrong place.

    Two properties this must have and does. It **never raises**: a validator error is a foreign
    object and every attribute read here is defensive, so a shape this does not recognise (a test
    double, another library, a future `xmlschema`) answers `None` and the caller falls back to the
    text patterns. And it **stores nothing**: the schema's declarations are read to count, exactly
    like the message is read to match, and what leaves is one word of this project's vocabulary.

    The known limit, stated rather than hidden: a tag reaching the parent through a substitution
    group whose head -- not the tag itself -- is what the model declares is counted as undeclared.
    `xmlschema` reports such a child as unexpected only when it is not a valid substitute, and the
    AUTOSAR schema this milestone validates against declares no substitution groups at all.
    """
    tag = getattr(error, "invalid_tag", None)
    parent = getattr(error, "elem", None)
    index = getattr(error, "index", None)
    declared = getattr(getattr(error, "validator", None), "iter_elements", None)
    if not isinstance(tag, str) or not isinstance(parent, Element) or not callable(declared):
        return None
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        return None
    try:
        room = _declared_room(declared(), tag)
        if room == 0:
            return KIND_ELEMENT_NOT_PERMITTED_HERE
        if room is None:
            return KIND_WRONG_ELEMENT_ORDER
        written_before = sum(1 for child in list(parent)[:index] if child.tag == tag)
    except Exception:  # noqa: BLE001 -- a foreign object; an unrecognised shape is not an answer.
        return None
    return KIND_ELEMENT_NOT_PERMITTED_HERE if written_before >= room else KIND_WRONG_ELEMENT_ORDER


def _declared_room(declarations: Iterable[Any], tag: str) -> Optional[int]:
    """How many `tag` children the content model declares room for: `None` unbounded, `0` for none.

    The maximum across the declarations that name the tag rather than their sum: a model that offers
    the same child in two branches offers whichever branch admits the most, and adding them up would
    invent room no single traversal has. A `max_occurs` that is neither an integer nor `None` is
    read as unbounded, because the tag *is* declared and "the element belongs here" is then the
    weaker and safer of the two answers.
    """
    room = 0
    for declaration in declarations:
        if getattr(declaration, "name", None) != tag:
            continue
        limit = getattr(declaration, "max_occurs", 1)
        if limit is None or not isinstance(limit, int) or isinstance(limit, bool):
            return None
        room = max(room, limit)
    return room


def validate_documents(
    paths: Iterable[Union[str, Path]],
    *,
    schema_dir: Optional[Union[str, Path]] = None,
    entry: Optional[str] = None,
    release: Optional[str] = None,
    source_label: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
    validator_factory: Optional[Callable[[Path], Any]] = None,
    require_root: Optional[str] = loading.ROOT_ELEMENT_NAME,
    resolution: Optional[schema_source.SchemaResolution] = None,
) -> ValidationRun:
    """Validate every document in `paths` against the one schema trusted configuration names.

    One run, one schema, resolved once: `schema_dir`, `entry`, `release` and `source_label` are an
    explicit argument or their own `XAVET_ARXML_SCHEMA_*` environment variable and come from nowhere
    else. Never raises for anything it cannot satisfy -- see this module's docstring.

    `resolution` is that same resolution, already performed. It exists for a caller which had to
    resolve first to answer a question of its own -- the CLI distinguishes "no schema was configured"
    from "a directory was configured and nothing was declared about it", which only the resolver
    knows -- and would otherwise pay for a second walk of the whole import closure, parsing and
    hashing every file in it twice per invocation. The four declaration arguments are ignored when it
    is given, because it *is* their answer.

    `require_root` is the local name an accepted document's root element must have, defaulting to
    `AUTOSAR`; `None` accepts any root, which is what lets this project's own fixture schemas (which
    are deliberately not AUTOSAR) exercise the same code path rather than a parallel one.
    """
    if resolution is None:
        resolution = schema_source.resolve_schema_source(
            schema_dir=schema_dir,
            entry=entry,
            release=release,
            source_label=source_label,
            environ=environ,
        )
    documents = [Path(path) for path in paths]

    if resolution.reason is not None:
        return _blocked_run(resolution.schema, resolution.reason, resolution.detail, documents)

    schema = resolution.schema
    assert schema is not None  # A resolution with no reason carries a schema, by construction.
    assert resolution.directory is not None
    factory = validator_factory or default_validator_factory
    try:
        # The *call* is silenced, not just the default factory's body: a factory is an injected
        # seam, and whatever builds a validator behind it -- this module's own default, another
        # library, a caller's wrapper -- speaks the same `warnings.warn` channel into stderr.
        with _validator_warnings_silenced():
            validator = factory(resolution.directory.joinpath(*schema.entry.split("/")))
    except ValidatorUnavailable as exc:
        # The exception's own text is the detail, because there are two distinguishable ways to have
        # no usable validator -- none installed at all, and one older than this project supports --
        # and an operator can act on only one of them at a time. It is safe to print by contract:
        # `ValidatorUnavailable` is raised by this module and by injected factories, never by the
        # library, so its words are this project's own.
        return _blocked_run(
            schema,
            REASON_VALIDATOR_UNAVAILABLE,
            str(exc)
            or "the optional 'xsd' extra is not installed; install it to validate against a schema",
            documents,
        )
    except SchemaNotBuildable:
        return _blocked_run(
            schema,
            REASON_SCHEMA_INCOMPLETE,
            f"the schema entry {schema.entry!r} could not be assembled into a schema",
            documents,
        )

    validated = {
        str(path): _validate_one(path, schema, validator, require_root) for path in documents
    }
    return ValidationRun(
        schema=schema,
        reason=None,
        detail=_validator_failure_detail(schema, validated),
        documents=validated,
        validator=describe_validator(validator),
    )


def to_mapping(validation: SchemaValidation) -> dict[str, Any]:
    """`validation` as the JSON/YAML-ready shape `arxml-schema-validation.schema.json` describes.

    Every key is present on every outcome, including the null ones: a record whose fields appear and
    disappear would let "no reason" and "reason not written yet" look alike, and the schema's
    `required` list is what makes the difference checkable.
    """
    return {
        "outcome": validation.outcome,
        "reason": validation.reason,
        "schema": None if validation.schema is None else schema_to_mapping(validation.schema),
        "document_digest": validation.document_digest,
        "violations": [
            {
                "path": violation.path,
                "kind": violation.kind,
                "location": {
                    "line": violation.location.line,
                    "column": violation.location.column,
                },
            }
            for violation in validation.violations
        ],
    }


def schema_to_mapping(schema: SchemaSource) -> dict[str, Any]:
    """`schema` as the `schema_source` block both committed schemas describe.

    Public because the record carries the very same block once for a whole run: one function, so a
    single-document outcome and an aggregate cannot drift into two spellings of one declaration.
    """
    return {
        "entry": schema.entry,
        "release": schema.release,
        "source_label": schema.source_label,
        "closure_digests": dict(sorted(schema.closure_digests.items())),
    }


def _blocked_run(
    schema: Optional[SchemaSource],
    reason: str,
    detail: Optional[str],
    documents: list[Path],
) -> ValidationRun:
    """Every document blocked for the same run-scoped reason, each still carrying its own digest."""
    return ValidationRun(
        schema=schema,
        reason=reason,
        detail=detail,
        documents={
            str(path): SchemaValidation(
                outcome=OUTCOME_BLOCKED,
                reason=reason,
                schema=schema,
                document_digest=_digest(path),
            )
            for path in documents
        },
    )


def _digest(path: Path) -> Optional[str]:
    """The document's SHA-256, or `None` when there are no bytes to hash.

    Hashed even for a document nothing will validate: the record has to name *which* document went
    unchecked, and a digest reachable only through a successful validation could not do that.
    """
    try:
        return loading.document_digest(path)
    except loading.LoadError:
        return None


def _validate_one(
    path: Path, schema: SchemaSource, validator: Any, require_root: Optional[str]
) -> SchemaValidation:
    """One document, against an already-built validator shared by the whole run."""
    try:
        document = loading.load_document(path, require_root=require_root)
    except loading.LoadError as refusal:
        # Two of the loader's nine reasons are a verdict rather than a block -- see
        # `RECLASSIFIED_LOAD_REASONS`. The other seven collapse into one blocked reason by design:
        # the assessor is told the document could not be read, and the loader's own sentence rides
        # along on `detail` for the operator's console so that a missing file is not reported as a
        # limit breach. The refusal is deliberately not chained; the bytes are hashed anyway, if they
        # can be read at all, so the record still names which document went unchecked.
        digest = _digest(path)
        if refusal.reason in RECLASSIFIED_LOAD_REASONS and digest is not None:
            return SchemaValidation(
                outcome=OUTCOME_INVALID,
                reason=None,
                schema=schema,
                document_digest=digest,
                violations=(_not_well_formed_violation(refusal),),
            )
        return SchemaValidation(
            outcome=OUTCOME_BLOCKED,
            reason=REASON_DOCUMENT_UNREADABLE,
            schema=schema,
            document_digest=digest,
            detail=refusal.detail,
        )

    try:
        violations = _violations(document, validator)
    except Exception as exc:
        # As broad as the guard around the schema *build*, and for the same two reasons: the
        # library's exception hierarchy is not importable in the environments this module must also
        # work in, and its text is written by the library and can quote the schema. A validator that
        # cannot get through a document leaves the check unperformed, which is a recorded `blocked`
        # outcome -- never an exception escaping into a CLI whose exit-3 path prints a traceback,
        # which is the one output channel that could carry the schema's own words.
        #
        # One exception to that: a failure raised by *this package's own code* is not a statement
        # about the operator's schema, and recording it as one would answer `schema-incomplete`
        # about a schema that is fine while hiding a defect here. Those are re-raised, and the
        # CLI's exit-3 guard is the right place for them -- their text is this project's own.
        if _raised_inside_this_package(exc):
            raise
        return SchemaValidation(
            outcome=OUTCOME_BLOCKED,
            reason=REASON_SCHEMA_INCOMPLETE,
            schema=schema,
            document_digest=document.digest,
        )

    return SchemaValidation(
        outcome=OUTCOME_INVALID if violations else OUTCOME_VALID,
        reason=None,
        schema=schema,
        # The loader hashed the same bytes it parsed, which is a stronger guarantee than re-reading
        # the file would be: a document that changed between the two reads cannot go unnoticed.
        document_digest=document.digest,
        violations=violations,
    )


#: Where a whole-document violation is placed if the loader somehow reported no position at all.
#: Both reclassified refusals do carry one today -- expat reports where it stopped, and a wrong root
#: element is reported at the element itself -- so this is a fallback rather than a path in use, and
#: the first line and column of a document is the only position that is true of every document.
_DOCUMENT_START = loading.Location(line=1, column=0)


def _not_well_formed_violation(refusal: loading.LoadError) -> SchemaViolation:
    """The one violation a document refused by :data:`RECLASSIFIED_LOAD_REASONS` carries.

    Everything in it is the loader's or this module's own: the kind is from the closed vocabulary,
    the address is the structural path the loader was inside when it stopped (`None` where no element
    was open, which is representable precisely so that this case need not invent one), and the
    position is where the parser stopped. The loader's `detail` is *not* carried -- a violation has
    no message field at all, which is what keeps a parser's phrasing out of a committed record.
    """
    return SchemaViolation(
        path=refusal.path,
        kind=KIND_DOCUMENT_NOT_WELL_FORMED,
        location=refusal.location or _DOCUMENT_START,
    )


def _violations(document: loading.LoadedDocument, validator: Any) -> tuple[SchemaViolation, ...]:
    """Every violation the validator reports, translated and sorted.

    Sorted by `(path, kind)` and then by position, so two runs over the same bytes produce the same
    sequence: a validator is free to report in whatever order its own traversal reaches things, and
    a record that changed byte for byte between identical runs could not be diffed or pinned.

    The addressing is the loader's own, taken from the map it built while parsing rather than
    re-derived here. There is one implementation of the numbering rule, and every path a violation
    carries therefore has a recorded position by construction: an element the loader never saw is
    not addressable at all and is reported against the document's root.

    The document's namespace map is handed to the validator with it. Expat consumes the declarations,
    so a prefixed *value* -- `xsi:type="d:Derived"` -- would otherwise be unresolvable and a
    schema-valid document would come back invalid. The map is **flat**: one URI per prefix for the
    whole document, first declaration winning. That is a stated limitation rather than a design --
    `iter_errors` takes a single map and has nowhere to put a per-subtree one, so a document that
    rebinds a prefix in a nested subtree *and* uses that prefix in a QName-valued position
    (`xsi:type`, an identity-constraint field) can be judged against the outer binding. It cannot
    change a verdict for AUTOSAR R22-11, whose schema declares no `xsd:QName` type and no
    `key`/`keyref`/`unique`; it is recorded here because the next release, or another schema, need
    not stay that way.

    The whole loop runs with the library's warnings and log records dropped: `iter_errors` is where
    it reports a non-equivalent type table or a failed import, and those messages interpolate the
    schema's own declarations onto stderr. See :func:`_validator_warnings_silenced`.
    """
    paths = document.element_paths
    root_path = paths[document.root]
    found: list[SchemaViolation] = []
    with _validator_warnings_silenced():
        for error in validator.iter_errors(document.root, namespaces=dict(document.namespaces)):
            element = getattr(error, "elem", None)
            path = paths.get(element, root_path) if isinstance(element, Element) else root_path
            found.append(
                SchemaViolation(
                    path=path,
                    kind=_violation_kind(error),
                    location=document.locations[path],
                )
            )
    # `v.path or ""` rather than `v.path`: every violation this function builds is addressed, but the
    # key has to be total over the type -- a `None` path and a string path cannot be compared, and
    # the one shape that carries `None` (a whole-document violation) must not be able to make sorting
    # raise if it ever reaches here.
    return tuple(
        sorted(found, key=lambda v: (v.path or "", v.kind, v.location.line, v.location.column))
    )


def _validator_failure_detail(
    schema: SchemaSource, validated: Mapping[str, SchemaValidation]
) -> Optional[str]:
    """The run's `detail` when the validator failed part-way through one or more documents.

    The only way a document reaches `schema-incomplete` once a validator has been *built* is
    :func:`_validate_one`'s guard, so the failure is derived from the outcomes rather than signalled
    alongside them -- one statement of the rule instead of two that can disagree.

    This is the one place a run carries a `detail` with no `reason`: the failure is per document,
    not run-scoped, but the words belong to the run because they are the same for every document it
    hit. Without them the CLI prints `not checked: schema-incomplete` and sends an operator to look
    at their schema directory, which is the one thing already known to be sound here -- the closure
    resolved and every file in it was digested before this could happen.
    """
    failed = [
        key
        for key, validation in validated.items()
        if validation.reason == REASON_SCHEMA_INCOMPLETE
    ]
    if not failed:
        return None
    return (
        f"the validator could not get through {len(failed)} of {len(validated)} document(s) "
        f"against the schema entry {schema.entry!r}; the closure resolved and every file in it was "
        "digested, so this is the validator or the schema itself rather than a missing import -- "
        "check that the installed 'xmlschema' is one this project supports"
    )


#: This package's own directory, used to tell a defect in this project's code from a failure inside
#: the validator library. Resolved once at import: the comparison happens per exception, and a
#: symlinked checkout must not make it answer differently than it did a moment ago.
_PACKAGE_DIRECTORY = Path(__file__).resolve().parent


def _raised_inside_this_package(exc: BaseException) -> bool:
    """Whether `exc` was raised by code in :mod:`tools.assessment.arxml` itself.

    The innermost frame decides: an error out of the validator library resumes inside *its* frames,
    while a `KeyError` in this module's own translation of a violation ends here. Deliberately not
    the whole traceback -- every frame chain starts in this package, so "any frame" would be true of
    every exception and this guard would swallow nothing at all.

    Test doubles live under `tools/assessment/tests/`, outside this directory, so a fake validator
    raising on purpose is still treated as the library it stands in for.
    """
    traceback = exc.__traceback__
    innermost = None
    while traceback is not None:
        innermost = traceback.tb_frame.f_code.co_filename
        traceback = traceback.tb_next
    if innermost is None:
        return False
    try:
        _filesystem.resolve(innermost).relative_to(_PACKAGE_DIRECTORY)
    except (OSError, ValueError):
        # Worst-placed of the four `resolve()` guards, and so the widest: this runs *inside* an
        # `except` handler, so an exception escaping here replaces the original one and the failure
        # the caller was about to classify is lost. `OSError` is the answer for a symlink loop and
        # `ValueError` the one for a NUL byte; neither says anything about whether the frame belongs
        # to this package, so both mean "not ours".
        return False
    return True


def _violation_kind(error: Any) -> str:
    """The kind for one validator error: structure where structure can answer, text otherwise.

    Two boundaries in one order, and the order is the point. :func:`classify_children_violation`
    reads the parent's content model and can separate a misplaced child from a forbidden one, which
    the sentence cannot; it declines (`None`) for every error that is not about a child's placement,
    and for those the phrasing is all there is and :func:`classify_violation_kind` reads it. Neither
    keeps anything: what leaves is one of :data:`VIOLATION_KINDS`.
    """
    structural = classify_children_violation(error)
    if structural is not None:
        return structural
    return classify_violation_kind(_error_text(error))


def _error_text(error: Any) -> Optional[str]:
    """The validator's own phrasing, for classification only.

    The validator's `reason` where there is one -- it is the sentence about the document, without
    the surrounding report -- and the error's string form otherwise, because the point is to
    classify as well as the library allows and an error with no `reason` still says something. Two
    tiers, not three: `message` sits between them on some error shapes and above `str()` on none, so
    a third tier would only be a third thing to keep true. Nothing derived from the text is stored:
    it goes straight into :func:`classify_violation_kind` and is discarded there.
    """
    reason = getattr(error, "reason", None)
    if isinstance(reason, str) and reason:
        return reason
    return str(error)
