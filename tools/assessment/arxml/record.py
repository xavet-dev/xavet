"""The validation record: one run, one schema, several documents.

A record is the committable half of a validation run. The schema it was run against never enters
this repository -- it is licensed content -- so what is written down is the operator's declaration
of which release they pointed at, the SHA-256 of every file in the resolved import closure, and one
outcome per document with its own digest. The same trade `reference/epb/PROVENANCE.md` already makes
for the upstream release package: the licensed bytes stay out, the digest goes in. That digest is
also what lets CI police a check it can never perform itself -- it cannot validate without a schema,
but it can compare a file against the hash the record claims was validated, and fail when they
differ.

Four decisions carry the module, and in each of them the obvious implementation is wrong in a way a
green test suite would not show.

**One schema block for the whole record.** A record is the result of a *single* run against a
*single* schema. Letting its documents disagree about which schema validated them would make the
aggregate meaningless, so the schema lives at the top and :func:`build_record` refuses a run whose
documents do not all point at it. A run against a different schema produces a different record.

**A record names what read the documents, not only what they were read against.** The `schema` block
pins the operator's declaration and the SHA-256 of every file in the closure; the `validator` block
pins the library and version that assembled that closure and produced the verdicts. Both are needed
to reproduce a verdict, and only one of them was obvious: the accepted `xmlschema` range spans four
major versions, and on releases below the declared floor the very same closure and the very same
bytes answered `blocked` for every document rather than `invalid` for two. A record that pinned its
inputs but not its instrument would let that difference pass unnoticed. It is `null` exactly when no
validator was ever built, which is every run-scoped `blocked` reason.

**`documents` is a map keyed by path, not a list of `{path, ...}` items.** Two invariants decided
this, and both are ones JSON Schema cannot carry: `uniqueItems` compares *whole items*, so two
entries with the same path and any difference elsewhere are "unique" by its definition, and
lexicographic sortedness is not expressible at all. Keying makes uniqueness structural -- a
duplicate is not representable -- and makes membership unordered, so there is nothing left to sort
semantically.

**Byte-stability is this module's job, not the schema's.** What the keyed shape leaves outside the
schema is the one property a committed, diffable artifact actually needs: two runs over the same
input must produce identical bytes. So every map is emitted in sorted key order and every mapping in
its documented field order, by :func:`render_record` rather than by whoever happened to build the
value -- which is why rendering a record read back with its keys in any order at all produces the
canonical bytes again.

**Reading validates.** :func:`read_record` puts every record it parses through the committed
aggregate schema before returning it, so a record carrying a `message` field, an absolute document
key or a contradictory outcome is refused at the boundary rather than downstream. A record is a file
in a repository: it can be hand-edited, merged badly, or written by an older version of this code,
and a reader that trusted it would be the way a validator's message finally reached a report.

**Known limitation: reading is validated but not bounded.** :func:`read_record` reads the file with
a bare `read_text()`, parses it with `yaml.safe_load`, catches `yaml.YAMLError` alone, and then
hands the result to :func:`validate_record` -- the same schema validator M3B-2a spent three review
rounds bounding in `tools.assessment.compare.reading.read_yaml_document`, because a small document
can make it do a large walk. All three of the bounds that reader grew are absent here: the byte cap
(`loading.MAX_YAML_INPUT_BYTES`), so an input of unknown size is read whole; the `RecursionError`
catch, so deeply nested input raises one -- a `RuntimeError`, not a `yaml.YAMLError` -- and escapes
this module's contract as a traceback rather than a :class:`RecordError`; and the refusal of YAML
aliases, so an alias bomb two levels deep still parses to a DAG that the validator walks as a tree.

It was left alone deliberately, and both halves of the reason should travel with the note. A
validation record is a project-authored artifact committed to this repository, not an input the
assessed party supplies; and byte-identity of `tools/harness/` to that milestone's branch point was
an acceptance criterion of the work that added those bounds, so they were added where untrusted
input actually arrives rather than everywhere the validator is called. Two facts bound what is
exposed, both verified when this note was written: `xavet arxml compare` does **not** route through
here -- `compare.comparison` imports this module only for :func:`document_key` and
:func:`validate_record`, and reads the record's own bytes through the bounded, alias-free
`reading.read_yaml_document` -- and :func:`read_record` has no production caller anywhere in this
tree today, only this module and the tests. What is written down here is therefore latent public
API, not a live route. The first caller that points it at a record this project did not write is
the one that has to close it: read through `reading.read_yaml_document`, or teach this function the
same three bounds.

Two things a record deliberately does **not** carry. It has no run-scoped `reason`/`detail` field:
the reason reaches every document that was blocked by it, and the detail names options and
environment variables for an operator reading console output, not for an artifact that gets
committed. And no path in it is absolute -- document keys are relative to the `base_dir` the caller
names (the directory the command was run from, which is the repository root for a record committed
here) and closure-digest keys to the schema directory, both by construction, because the record
travels and the operator's filesystem must not travel with it.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Union

import yaml

from tools.assessment import _filesystem, _yaml_loading
from tools.assessment import schema as assessment_schema
from tools.assessment._atomic_write import atomic_write_bytes
from tools.assessment.arxml import schema_validation
from tools.assessment.arxml.schema_validation import ValidationRun

#: The committed schema describing this object -- **the aggregate**. Task 4's
#: `arxml-schema-validation` describes one document's outcome and cannot validate a record at all,
#: which is exactly why the two are separate documents rather than one with optional halves.
RECORD_SCHEMA_NAME = "arxml-schema-validation-record"

#: The record format's own version. A string, and a second value would be a deliberate migration
#: that edits the committed schema -- not something a writer may invent.
RECORD_SCHEMA_VERSION = "1"

#: The conventional file name a record is written to beside the documents it describes. Named here
#: so this project's own readers of a record -- the reference-verdict suite and the CI currency
#: guard, which both locate `reference/epb/arch/<this name>` -- quote one definition rather than
#: three. The CLI deliberately does *not* read it: `--out-record` is an operator-named path, and a
#: verb that silently preferred a conventional name would be deciding where evidence goes.
RECORD_FILE_NAME = "arxml-schema-validation.record.yaml"

#: The documented field order of a record and of everything nested in it. Emission order is not
#: cosmetic here: it is what makes two runs over the same input produce identical bytes, which is
#: what makes the artifact diffable and pinnable. Sorted order is used for the two *maps* --
#: `documents` and `closure_digests` -- and this declared order for everything else, so a record
#: reads in the shape its schema documents rather than alphabetically.
RECORD_KEY_ORDER = ("schema_version", "schema", "validator", "validated_at", "documents")
SCHEMA_KEY_ORDER = ("entry", "release", "source_label", "closure_digests")
VALIDATOR_KEY_ORDER = ("name", "version")
DOCUMENT_KEY_ORDER = ("document_digest", "outcome", "reason", "violations")
VIOLATION_KEY_ORDER = ("path", "kind", "location")
LOCATION_KEY_ORDER = ("line", "column")


class RecordError(Exception):
    """A record could not be built, written, read or validated.

    One exception class rather than a hierarchy, because every caller does the same thing with it:
    the command surface reports it and exits. Distinct from the `blocked` *outcomes* this milestone
    is built around -- those are answers about a document, recorded and returned; this is a
    statement that the record itself is unusable.
    """


class DocumentKeyError(RecordError):
    """One document has no key relative to the directory the record's keys are stated against.

    The one refusal in this module that is not a statement about the record's *contents*: the run
    happened, every verdict in it is sound, and the only thing missing is a name a reader of the
    committed file could resolve. It is a subclass rather than a separate exception so that every
    existing handler of :class:`RecordError` still catches it, while a caller that must tell "this
    document is not under the key root" from "the record itself is broken" -- the command surface,
    which stays silent about the first only when there is nothing to commit -- can do so without
    matching on message text.
    """


def build_record(
    run: ValidationRun,
    *,
    base_dir: Union[str, Path],
    validated_at: Optional[Union[str, date]] = None,
) -> dict[str, Any]:
    """The record for `run`, with every document keyed by its path relative to `base_dir`.

    `base_dir` is the root the keys are stated against -- the repository root in practice. A
    document outside it has no representable key, which is a refusal rather than a fallback to an
    absolute path: the record is committed, and a key nobody else can resolve is worse than no
    record at all.

    Raises :class:`DocumentKeyError` for a document outside `base_dir`, and the plain
    :class:`RecordError` for two documents that would collide on one key while disagreeing about
    their outcome, for a document validated against a different schema than the run's, and for a
    `validated_at` that is not a plain date. The distinction is the caller's to act on: the first
    says a verdict has no committable *name*, the rest say the record itself is unusable.
    """
    documents: dict[str, Any] = {}
    for path, validation in run.documents.items():
        if validation.schema != run.schema:
            raise RecordError(
                "a record covers one run against one schema, and "
                f"{Path(path).name!r} was validated against a different one"
            )
        key = document_key(path, base_dir)
        document = _document_mapping(validation)
        if documents.get(key, document) != document:
            raise RecordError(f"{key!r} was validated twice in one run with two different outcomes")
        documents[key] = document

    record = {
        "schema_version": RECORD_SCHEMA_VERSION,
        "schema": (None if run.schema is None else schema_validation.schema_to_mapping(run.schema)),
        "validator": (
            None if run.validator is None else schema_validation.validator_to_mapping(run.validator)
        ),
        "validated_at": _validated_at(validated_at),
        "documents": documents,
    }
    record = _canonical(record)
    # Validated here as well as in `render_record`, which is not redundancy but two different
    # boundaries: a caller that only ever *builds* a record must not be handed an invalid one, and a
    # record reaching `render_record` may have come from anywhere, including a file. The document is
    # small, and the alternative is one of the two boundaries being open.
    validate_record(record)
    return record


def document_key(path: Union[str, Path], base_dir: Union[str, Path]) -> str:
    """`path` as the repository-relative, POSIX-separated key a record files a document under.

    Both sides are resolved before the comparison, so a symlinked working directory and a relative
    invocation produce the same key as an absolute one. The refusal names only the file's own name:
    a message travels into console output, and neither the record nor a line printed beside it may
    carry the operator's filesystem.
    """
    root = Path(base_dir).expanduser()
    candidate = Path(path).expanduser()
    # A relative document is relative to `base_dir`, which is what the keys are stated against --
    # not to the process's current directory. The CLI passes the current directory as `base_dir`, so
    # the two agree there; for any other caller, resolving against the process would silently key a
    # document under a root nobody named.
    candidate = candidate if candidate.is_absolute() else root / candidate
    try:
        relative = _filesystem.resolve(candidate).relative_to(_filesystem.resolve(root))
    except (OSError, ValueError):
        # `OSError` is a symlink loop, and a document that is one is something an assessed party can
        # put in a delivered tree. `_filesystem.resolve` refuses it on every Python version, where
        # `Path.resolve` returns the loop's own path from 3.13 on and would key a document that
        # nobody can open. The error's text holds the absolute path, so it must not leave here: this
        # function exists to keep the operator's filesystem out of the output.
        raise DocumentKeyError(
            f"{Path(path).name!r} lies outside the directory the record's keys are relative to, "
            "so it has no repository-relative key"
        ) from None
    key = relative.as_posix()
    if not key or key == ".":
        raise DocumentKeyError("a record's document key names a file, not the directory itself")
    return key


def validate_record(record: Mapping[str, Any]) -> None:
    """Check `record` against the committed aggregate schema, raising :class:`RecordError` if it
    fails.

    Every issue is reported at once rather than the first: a record is edited by hand often enough
    that fixing one problem per run would be its own small defeat.
    """
    result = assessment_schema.validate_data(
        record, RECORD_SCHEMA_NAME, source_label="<validation record>"
    )
    if not result.ok:
        raise RecordError(
            f"the record is not a valid {RECORD_SCHEMA_NAME}: "
            + "; ".join(str(issue) for issue in result.issues)
        )


def render_record(record: Mapping[str, Any]) -> str:
    """`record` as the exact bytes it is committed as: canonical order, YAML, trailing newline.

    Validated first, then canonicalized: the ordering below rebuilds the document field by field, so
    it can only be total over records the schema already accepts -- a record carrying an unknown key
    would otherwise be silently dropped by the very function whose job is to preserve it.
    """
    validate_record(record)
    body = yaml.safe_dump(
        _canonical(record), sort_keys=False, default_flow_style=False, allow_unicode=True
    )
    return body if body.endswith("\n") else body + "\n"


def write_record(record: Mapping[str, Any], path: Union[str, Path]) -> Path:
    """Write `record` to `path` in canonical form and return the path written.

    Written to a temporary file in the same directory and moved into place with `os.replace`, which
    is this repository's write protocol and is what makes the result all-or-nothing: a record is a
    committed artifact, `read_record` refuses a truncated one, and a half-written file is worse than
    none. The protocol itself is :func:`tools.assessment._atomic_write.atomic_write_bytes`, shared
    with `workbench/storage.py`, which established it -- a leaf helper both import, as
    `_canonical_json.py` already is for the digest both sides of that boundary need. Importing
    `storage` instead is what would invert the `cli -> arxml` dependency this package has no part
    in; importing a helper that depends on neither inverts nothing.

    Missing parent directories are created, because the caller naming an output path has already
    said where the record goes. A filesystem failure is a :class:`RecordError` like every other
    failure here, so one exception class covers the whole surface -- and it names only the file's
    own name: an `OSError`'s own text carries the absolute path it failed on, and this message
    travels into console output, which is also why the original is deliberately not chained.
    """
    target = Path(path)
    body = render_record(record).encode("utf-8")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(target, body)
    except OSError:
        raise RecordError(f"the record could not be written to {target.name}") from None
    return target


def read_record(path: Union[str, Path]) -> dict[str, Any]:
    """Load the record at `path`, validated against the committed aggregate schema.

    Never returns an unvalidated record -- see this module's docstring. Raises
    :class:`RecordError` for an unreadable file, a document that is not YAML, and one that is YAML
    but not a record.
    """
    source = Path(path)
    try:
        text = _filesystem.read_text(source)
    except OSError:
        # Named by its own name and nothing more: an `OSError`'s text carries the absolute path it
        # failed on, and this message travels into console output like every other refusal here.
        raise RecordError(f"the record at {source.name} could not be read") from None
    try:
        data = _yaml_loading.safe_load(text)
    except yaml.YAMLError as exc:
        raise RecordError(f"the record at {source.name} is not valid YAML: {exc}") from exc
    if not isinstance(data, Mapping):
        raise RecordError(f"the record at {source.name} is not a mapping")
    validate_record(data)
    return dict(data)


def _validated_at(value: Optional[Union[str, date]]) -> str:
    """The run's date, as `YYYY-MM-DD`, defaulting to today.

    A date and nothing finer. A wall-clock time would make two otherwise identical runs produce
    different bytes while establishing nothing an assessor acts on, and a timezone or a machine name
    would put the operator's environment into a committed artifact. `datetime` is refused rather
    than truncated: silently dropping the part of a value the caller passed is how a record ends up
    claiming a precision nobody chose.
    """
    if value is None:
        return date.today().isoformat()
    if isinstance(value, datetime):
        raise RecordError(
            "a record is dated to the day; a timestamp carries a precision it may not"
        )
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise RecordError(f"{text!r} is not a date of the form YYYY-MM-DD") from None
    if parsed.isoformat() != text:
        raise RecordError(f"{text!r} is not a date of the form YYYY-MM-DD")
    return text


def _document_mapping(validation: schema_validation.SchemaValidation) -> dict[str, Any]:
    """One document's outcome, without the schema block the record carries once for the whole run.

    Field order is left to :func:`_canonical`, which every record passes through, so the one place
    that decides emission order is the one place byte-stability is claimed.
    """
    document = dict(schema_validation.to_mapping(validation))
    document.pop("schema", None)
    return document


def _ordered(source: Mapping[str, Any], order: tuple[str, ...], **rebuilt: Any) -> dict[str, Any]:
    """`source` rebuilt in `order`, with `rebuilt` supplying the fields that are canonicalized.

    The declared order and the emitted order are one statement rather than two: the `*_KEY_ORDER`
    constants above are what this reads, so a field added to one and not the other cannot happen.
    Total only over mappings the committed schema already accepts, which is why
    :func:`render_record` validates before canonicalizing -- a record carrying an unknown key would
    otherwise be silently dropped by the very function whose job is to preserve it.
    """
    return {key: rebuilt[key] if key in rebuilt else source[key] for key in order}


def _canonical(record: Mapping[str, Any]) -> dict[str, Any]:
    """`record` rebuilt in canonical order: declared field order, sorted maps, all the way down."""
    schema = record["schema"]
    validator = record["validator"]
    documents = record["documents"]
    return _ordered(
        record,
        RECORD_KEY_ORDER,
        schema=None if schema is None else _canonical_schema(schema),
        validator=None if validator is None else _ordered(validator, VALIDATOR_KEY_ORDER),
        documents={key: _canonical_document(documents[key]) for key in sorted(documents)},
    )


def _canonical_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    digests = schema["closure_digests"]
    return _ordered(
        schema,
        SCHEMA_KEY_ORDER,
        closure_digests={key: digests[key] for key in sorted(digests)},
    )


def _canonical_document(document: Mapping[str, Any]) -> dict[str, Any]:
    """One document's outcome in canonical order.

    `violations` keeps the order it arrives in rather than being re-sorted: an array is ordered
    data, and `schema_validation` already emits violations sorted by `(path, kind, position)` so two
    runs over the same bytes agree. Re-sorting here would be a second statement of that rule, free
    to drift from the one that matters.
    """
    return _ordered(
        document,
        DOCUMENT_KEY_ORDER,
        violations=[_canonical_violation(violation) for violation in document["violations"]],
    )


def _canonical_violation(violation: Mapping[str, Any]) -> dict[str, Any]:
    return _ordered(
        violation,
        VIOLATION_KEY_ORDER,
        location=_ordered(violation["location"], LOCATION_KEY_ORDER),
    )
