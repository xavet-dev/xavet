"""Content-addressed, integrity-verified workspace storage for the assessor workbench.

Every byte a workbench operation persists goes through this module, and it enforces two properties
the rest of M2Da is built on:

- **Content addressing that is also an integrity check.** A tracked object's filename ends in the
  full (untruncated) hex of `_canonical_json.canonical_json_digest` over its own content, and
  :func:`read_content_addressed_object` recomputes that digest on *every* read and refuses a
  mismatch. Workspace content is untrusted, so "the file at the path `workspace.yaml` recorded" is
  never assumed to still be the content that was written there. This is a narrow,
  corruption-detection use of filename-embedded metadata -- nothing here *derives semantics* by
  parsing an opaque id, the pattern M2c2 forbade for `variant_ref`/`path_ref`.
- **The same guarantee for bytes that must not be interpreted** (M3A-1 Task 3): a developer's
  instruction set, a configuration baseline or a collected evidence file is not a JSON tree, and
  what has to be reproducible about it is the byte sequence the assessor was handed. Siblings rather
  than a generalization -- one digest answers "what does this content mean", the other "what are
  these exact bytes", and one function answering both would make a recorded hash ambiguous, which is
  the whole of what an evidence hash is for. What **production** writes through is the trio over
  bytes already in hand: :func:`read_source_bytes` + :func:`bytes_digest` +
  :func:`write_bytes_object`, so a caller that must both hash a source file and store it (which is
  every caller there is -- `session declare` today, M3A-2's evidence collection next) does so from
  **one** read rather than two that a mid-operation edit could make disagree, and
  :func:`read_file_object` reads one back. :func:`file_content_hash` and :func:`write_file_object`
  are the path-taking single-call spellings of that same store -- each performs its own read, which
  is exactly why the trio exists -- and have no production caller today; they remain the surface
  `test_storage.py` exercises the store's promises through.
- **An atomic manifest replace.** :func:`atomic_replace_manifest` writes a same-directory temp
  file and `os.replace`s it over the manifest its caller names -- `workspace.yaml` for an M2Da
  workspace, `session.yaml` for an M3A-1 session root. That single call is the commit protocol's
  commit point (`commit.py`, Task 5): everything before it is preparation that a crash discards,
  everything after it is a workspace that already carries the new state.

Consequences worth stating explicitly, because later tasks depend on them:

- **A rewrite of identical content is a no-op.** The path is a pure function of the content, so an
  unchanged artifact is neither rewritten nor re-timestamped, and a *changed* artifact lands beside
  its predecessor rather than over it -- the old bytes stay readable for anything (a review record,
  a `frozen/` bundle) that still references them by hash. "Identical" is checked, not assumed from
  the path's existence: an object corrupted in place is rewritten, so a rebuild heals it instead of
  silently reporting a hash for bytes that no longer have it.
- **A failure before the manifest replace can orphan a content-addressed file.** That is harmless by
  construction: no `workspace.yaml.objects` entry references it, so nothing ever reads it, and
  deliberately nothing cleans it up.

The module raises :class:`WorkbenchError` **and nothing else** -- including for ordinary filesystem
failures on the write path (`object-unwritable`, `workspace-manifest-unwritable`), which are wrapped
exactly as `audit.append_audit_event` and `lock` wrap theirs. A bare `OSError` escaping from here
would cross the public service boundary untranslated, because every service catches only
`WorkbenchError`; the CLI would report a read-only workspace or a full disk as exit 3 ("a genuine
programming bug"), and M2Db's stdio protocol would see an exception where the contract promises a
`Result`.

The module raises :class:`WorkbenchError` rather than returning a `Result`:
:func:`read_content_addressed_object` is one of the three raising primitives the CLI's top-level
guard explicitly backstops (`errors.py`), and the write/replace helpers sit *below* the service
boundary like every other raiser here, so every public service function catches these at its own
boundary and converts them there. The write path's own guards (:data:`_OBJECT_NAME_PATTERN`) matter
for the same reason `path_for`'s escape guard does: an object's base name can reach here from
untrusted workspace content, and a name carrying `/` or `..` would place the write outside its
category directory.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping, Union

import yaml

from tools.assessment import _filesystem
from tools.assessment._atomic_write import atomic_write_bytes
from tools.assessment._canonical_json import canonical_json_bytes, canonical_json_digest
from tools.assessment.workbench.errors import (
    WorkbenchError,
    json_tree_defect,
    parse_json,
    refuse_deep_tree,
)

#: The digest prefix `canonical_json_digest` emits. Stripped before the hex goes into a filename --
#: a `:` is legal on POSIX but not on every filesystem the workspace may live on, and this repo's
#: own reference bundles are expected to survive a round trip through one. Public, because every
#: service that *reports* a hash re-attaches it: one spelling of `sha256:` across the workbench, not
#: one per module.
DIGEST_PREFIX = "sha256:"

#: The two codes this module's *write* path reports an ordinary filesystem failure under -- a
#: read-only directory, a full disk, a path occupied by a directory. Named rather than written as
#: literals at the raise sites -- the package's usual spelling -- only because they are matched on
#: from outside this module: `test_storage.py` and `test_intake_service.py` assert on them by name.
#: What they stand for is the whole point of the wrapping: an `OSError` escaping here would cross
#: the public service boundary as an exception (every service catches only `WorkbenchError`), which
#: the CLI reports as exit 3 "a genuine programming bug" and M2Db's stdio protocol could not turn
#: into a `Result` at all. `audit`, `lock` and `cli/intake_commands` already wrap theirs the same
#: way.
OBJECT_UNWRITABLE_CODE = "object-unwritable"
WORKSPACE_MANIFEST_UNWRITABLE_CODE = "workspace-manifest-unwritable"

#: A tracked object's base name and extension are both bare slugs: no separators, no dots, no
#: whitespace. Anything else is rejected before it can compose a path (see the module docstring).
_OBJECT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

#: The one suffix every raw-bytes object is stored under (:func:`write_file_object`). Fixed rather
#: than derived from the source filename: a developer-supplied `Makefile`, `baseline.tar.gz` or
#: `README` has no slug-safe suffix to derive, and an untrusted name must never compose a path. It
#: satisfies :data:`_CONTENT_ADDRESS_PATTERN`, so both stores' objects parse as content addresses by
#: one rule.
FILE_OBJECT_EXT = "bin"

#: `<base_name>-<64 hex>.<ext>`. The hash is matched as *exactly* 64 lowercase hex characters:
#: a truncated or otherwise malformed suffix means the caller handed over a path this module never
#: wrote, which is a bug (or an attack), not a hash mismatch.
_CONTENT_ADDRESS_PATTERN = re.compile(r"^(?P<base>.+)-(?P<hash>[0-9a-f]{64})\.(?P<ext>[^.]+)$")


def _invalid_name(message: str) -> WorkbenchError:
    return WorkbenchError(code="invalid-object-name", message=message)


def _require_slug(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _OBJECT_NAME_PATTERN.match(value):
        raise _invalid_name(
            f"{label} must be a bare slug matching {_OBJECT_NAME_PATTERN.pattern!r}, got {value!r}"
        )
    return value


def content_hash_hex(content: Any) -> str:
    """The 64-character hex digest that addresses `content` (the `sha256:` prefix stripped).

    Raises :class:`WorkbenchError` (`object-not-serializable`) if `content` is not a plain JSON
    tree -- the invariant every `Result.data` and every tracked object shares.
    """
    return content_digest(content)[len(DIGEST_PREFIX) :]


def content_digest(content: Any) -> str:
    """The full `sha256:<64 hex>` digest that addresses `content` -- the form every service reports.

    :func:`content_hash_hex` is the same value with :data:`DIGEST_PREFIX` stripped, which is what a
    *filename* carries. Both spellings exist because both are needed; having one function per
    spelling is what stops each caller from re-attaching the prefix by hand.

    Raises :class:`WorkbenchError` (`object-not-serializable`) if `content` is not a plain JSON
    tree -- the invariant every `Result.data` and every tracked object shares.
    """
    # Checked *before* the digest is taken, so a non-JSON value can never be given an address at
    # all. `json.dumps` alone is too weak a gate in both directions: it accepts `float('nan')` /
    # `float('inf')` (its `allow_nan` default) and writes the bare tokens `NaN`/`Infinity` that no
    # strict JSON reader takes, and it silently stringifies non-string object keys. `json.loads`
    # accepts those same tokens, so a hand-written object file carrying them parses here, re-hashes
    # to its own filename, and flows out of `read_content_addressed_object` into a `Result.data`
    # that is not the plain JSON tree M2Db's stdio protocol is promised. Workspace content is
    # untrusted, so the check runs on every read as well as every write.
    defect = json_tree_defect(content)
    if defect is not None:
        raise WorkbenchError(
            code="object-not-serializable",
            message=f"object content is not a plain JSON tree: {defect}",
        )

    try:
        refuse_deep_tree(content)
        return canonical_json_digest(content)
    # `RecursionError` (not a `ValueError`) is what a tree nested past `MAX_NESTING_DEPTH` raises,
    # and it is refused before the encoder, whose own limit depends on the Python version. Untrusted
    # content must not produce the one exception that crosses a service boundary untranslated, on
    # either the read or the write side. `json_tree_defect` above is iterative and so returns
    # cleanly at any depth; this stays because the *encoder* is what can run out of stack.
    except (TypeError, ValueError, RecursionError) as exc:
        raise WorkbenchError(
            code="object-not-serializable",
            message=f"object content is not a plain JSON tree: {exc}",
        ) from exc


def _category_directory(category_dir: Union[str, Path]) -> Path:
    """`category_dir` made absolute, or `workspace-path-escape` when it is a link that leads out of
    the directory it stands in.

    The commit refuses an object outside the root as well, but only after it was written.
    """
    # `Path.cwd() / x` is `x` itself when `x` is already absolute, so this only anchors a relative
    # `category_dir` -- and it anchors it without collapsing anything (unlike `os.path.abspath`), so
    # a symlinked component still resolves physically for the containment checks downstream.
    # `Path.cwd()` is consulted only when it is needed: it raises a bare `FileNotFoundError` once
    # the process's working directory has been deleted, and that would escape this module's
    # "`WorkbenchError` and nothing else" contract for a `category_dir` that never needed anchoring.
    directory = Path(category_dir)
    directory = directory if directory.is_absolute() else Path.cwd() / directory
    try:
        _filesystem.resolve_inside(directory.parent, directory)
    except _filesystem.PathEscape as exc:
        raise WorkbenchError(
            code="workspace-path-escape",
            message=f"nothing was written into {directory}: it {exc}",
            location=directory.name,
        ) from exc
    return directory


def write_content_addressed_object(
    category_dir: Union[str, Path],
    base_name: str,
    content: Any,
    ext: str = "json",
) -> Path:
    """Persist `content` under `category_dir` at its own digest-suffixed path and return that path.

    The returned path is always **absolute**, whatever `category_dir` was. Its one consumer is
    `commit.commit_workspace_change`'s `updated_objects`, which rebases it onto the workspace root to
    record a root-relative manifest entry; a path returned relative to the *process's* directory
    (which is what `Path("./ws") / "intake"` yields) would be silently stored verbatim there and then
    joined against the root a second time on every later read, corrupting the manifest of any
    workspace named by a relative path other than `.`. Making the one path this module hands out
    unambiguous is what keeps that rebase a pure function of the two paths involved.

    The file is named `<base_name>-<64 hex>.<ext>` and holds the canonical-JSON serialization of
    `content` (sorted keys, compact separators) -- the very bytes the digest was taken over, so a
    reader that recomputes the digest of what it parsed gets the filename's hash back.

    If the path already **holds these exact bytes** the write is a no-op: there is nothing to
    change, and rewriting would only churn the file's mtime and open a window in which a concurrent
    reader sees a partial file. A *different* content lands at a different path, leaving the
    previous object untouched.

    A file already at that path whose bytes are *not* the canonical serialization of `content` is
    rewritten rather than adopted. That case is not "identical content already written": it is an
    object corrupted in place -- edited out of band, torn by a crashed writer, bit-rotted -- sitting
    at a path whose name promises this exact content. Returning it unchecked would let a rebuild
    report success over content it never actually wrote, and hand back a `content_hash` for bytes
    that do not have it (workspace content is untrusted, on the write path as much as the read
    path). Since the caller is holding the authoritative content, healing it is both possible and
    the only honest outcome.

    `ext` names the filename suffix only; the bytes are always canonical JSON (which is a YAML
    subset, so a `.yaml`-suffixed object still parses for a YAML-expecting consumer). Both
    `base_name` and `ext` must be bare slugs -- see the module docstring.
    """
    _require_slug(base_name, "base_name")
    _require_slug(ext.lstrip(".") if isinstance(ext, str) else ext, "ext")

    directory = _category_directory(category_dir)
    path = directory / f"{base_name}-{content_hash_hex(content)}.{ext.lstrip('.')}"
    try:
        already_written = _filesystem.exists(path)
        # A byte comparison, not a re-hash: canonical JSON is a deterministic function of the
        # content, so the bytes this call would write *are* the check.
        if already_written and _filesystem.read_bytes(path) == canonical_json_bytes(content):
            return path
    except OSError:
        # Not readable as the content it claims to hold -- and `exists` answers "no" for a
        # missing path, not for every failure: a component too long for the filesystem
        # (`ENAMETOOLONG`) surfaces as an `OSError` here too, and an `OSError` escaping this
        # module would break its "`WorkbenchError` and nothing else" contract. Either way, fall
        # through and rewrite, which is the same repair the mismatch branch performs and leaves the
        # object in the one state its name promises (a failure that persists is reported as
        # `object-unwritable` by the write below).
        pass

    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkbenchError(
            code=OBJECT_UNWRITABLE_CODE,
            message=f"cannot create the directory for tracked object {path}: {exc}",
            location=path.name,
        ) from exc
    # Written through a temp file for the same reason the manifest is: a crash mid-write must never
    # leave truncated bytes sitting at a path whose name promises a specific, complete content.
    _atomic_write_bytes(
        path, canonical_json_bytes(content), code=OBJECT_UNWRITABLE_CODE, location=path.name
    )
    return path


def read_content_addressed_object(path: Union[str, Path]) -> Any:
    """Load one content-addressed object, verifying its content against its own filename.

    Raises :class:`WorkbenchError` -- never returns unverified content -- for a path that is not
    content-addressed at all (`content-address-invalid`), an unreadable or unparseable file
    (`object-unreadable`), and content whose recomputed digest differs from the hash embedded in
    the filename (`content-hash-mismatch`), which is what an out-of-band edit, a torn write, or bit
    rot looks like from here.

    The digest is taken over the *parsed* object, so a semantically identical but differently
    formatted file (re-indented by hand, say) still reads clean: the check targets content drift,
    not byte-level formatting.

    `RecursionError` counts as unparseable -- whether it comes from parsing the file or from
    re-serializing what was parsed for the hash check -- and is caught for the same reason `OSError`
    is on the write path (module docstring): `parse_json` raises it -- not a `ValueError` -- for
    input nested past `errors.MAX_NESTING_DEPTH`, and this content is untrusted, so an object
    would otherwise leave here as the one exception that crosses every service boundary
    untranslated.
    """
    path = Path(path)
    match = _CONTENT_ADDRESS_PATTERN.match(path.name)
    if match is None:
        raise WorkbenchError(
            code="content-address-invalid",
            message=(
                f"{path.name!r} is not a content-addressed object name "
                "(expected '<base_name>-<64 hex>.<ext>')"
            ),
            location=path.name,
        )

    try:
        raw = _filesystem.read_bytes(path)
    except OSError as exc:
        raise WorkbenchError(
            code="object-unreadable",
            message=f"cannot read tracked object {path}: {exc}",
            location=path.name,
        ) from exc

    try:
        content = parse_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise WorkbenchError(
            code="object-unreadable",
            message=f"tracked object {path} is not parseable JSON: {exc}",
            location=path.name,
        ) from exc

    # The digest is recomputed by *re-serializing* what was just parsed, and a caller deep in the
    # stack can leave the encoder less of it than the document needs. That is this file being
    # unusable, not the caller handing over something unwritable, so it is reported in this
    # function's own documented vocabulary rather than leaking the write path's
    # `object-not-serializable` out of a read. `parse_json` yields nothing but plain JSON trees, so
    # depth is the only way to arrive here.
    try:
        actual = content_hash_hex(content)
    except WorkbenchError as exc:
        raise WorkbenchError(
            code="object-unreadable",
            message=f"tracked object {path} cannot be re-serialized for its hash check: {exc}",
            location=path.name,
        ) from exc
    expected = match.group("hash")
    if actual != expected:
        raise WorkbenchError(
            code="content-hash-mismatch",
            message=(
                f"tracked object {path} hashes to {actual}, but its path claims {expected}; "
                "the file has been modified out of band or is corrupt"
            ),
            location=path.name,
        )
    return content


def file_content_hash(path: Union[str, Path]) -> str:
    """The full `sha256:<64 hex>` digest **of the bytes at `path`**, read without interpretation.

    The sibling of :func:`content_digest`, and deliberately not a generalization of it. The two
    answer different questions and must keep answering them separately:

    - :func:`content_digest` hashes the *canonical serialization of a tree*, so the same document
      re-indented by hand, or reparsed with its keys in another order, digests identically. That is
      exactly right for a tracked JSON artifact, where content drift is the thing being detected and
      formatting is not.
    - This one hashes bytes it must not interpret. A developer's instruction set, a configuration
      baseline, and (M3A-2) a collected evidence file are not JSON trees at all -- and even when one
      happens to be, what has to be reproducible about it is the byte sequence the assessor was
      handed, whitespace included, not its meaning as a document.

    One function answering both would make a digest ambiguous: a reader could not tell whether a
    recorded hash promised "these bytes" or "this content", which is the whole of what an evidence
    hash is for. See :func:`write_file_object` for the store built on it.

    A caller that must both hash a source file *and* store it reads the bytes once instead, through
    :func:`read_source_bytes`, and passes them to :func:`bytes_digest` and
    :func:`write_bytes_object`: this function and :func:`write_file_object` each perform their own
    read, so a source edited between the two calls would leave a recorded digest naming bytes the
    store does not hold, with nothing anywhere comparing the two. That is every caller the workbench
    has -- `session declare` today, M3A-2's evidence collection next -- so **this spelling has no
    production caller**, and is kept as the store's tested path-taking surface rather than because
    something calls it.

    Raises :class:`WorkbenchError` (`object-unreadable`) if the file cannot be read -- this module
    raises `WorkbenchError` and nothing else (module docstring).
    """
    return bytes_digest(read_source_bytes(path))


def read_source_bytes(path: Union[str, Path]) -> bytes:
    """The bytes at `path`, read without interpretation, or `object-unreadable`.

    The one read behind :func:`file_content_hash` and :func:`write_file_object`, public because a
    caller that needs *both* answers about the same file must take them from **one** read. `session
    declare` is that caller: it records the digest in a declaration document and stores the bytes as
    an object named for their own digest, and two reads of a file this project does not own could
    return different bytes -- a divergence no later check could detect, because each digest verifies
    against its own read.

    The assessor named the file, so it may be a pipe (`--file <(...)`).
    """
    path = Path(path)
    try:
        return _filesystem.read_named_bytes(path)
    except OSError as exc:
        raise WorkbenchError(
            code="object-unreadable",
            message=f"cannot read the source file {path}: {exc}",
            location=path.name,
        ) from exc


def bytes_digest(payload: bytes) -> str:
    """The full `sha256:<64 hex>` digest of `payload` -- the raw-bytes counterpart of
    :func:`content_digest`, over bytes that are never parsed.

    Exists so the one rule for addressing bytes is written once: every caller that has already read
    a file (or holds bytes that never were one) composes the same prefix and the same hash here
    rather than re-spelling `DIGEST_PREFIX + hashlib.sha256(...)` at each site.
    """
    return DIGEST_PREFIX + hashlib.sha256(payload).hexdigest()


def write_file_object(
    category_dir: Union[str, Path], base_name: str, source_path: Union[str, Path]
) -> Path:
    """Copy the bytes at `source_path` into `category_dir` at their own digest, absolute path back.

    The raw-bytes counterpart of :func:`write_content_addressed_object`, and it makes the same three
    promises: the returned path is **absolute** (so `commit.commit_workspace_change` can rebase it
    onto the root without consulting the process's working directory), the write goes through a
    same-directory temp file and one `os.replace` (so a crash mid-write never leaves truncated bytes
    at a path whose name promises complete content), and a rewrite of identical bytes is a no-op
    while an object corrupted in place is healed rather than adopted.

    The stored name is **always** `<base_name>-<64 hex>.bin`. Unlike the JSON store, the extension is
    not a parameter: the source is a file this project did not write and whose name it does not
    control -- a `Makefile`, a `baseline.tar.gz`, a `README` with no suffix at all -- and
    `_OBJECT_NAME_PATTERN` accepts none of those as a slug. Deriving a suffix from the source would
    either reject ordinary files or let an untrusted name compose a path. The original filename is
    not lost: the caller records it in the declaration's (or evidence reference's) `locator`, which
    is where provenance belongs, while the object's own name carries only what this module
    guarantees about it. `.bin` keeps :data:`_CONTENT_ADDRESS_PATTERN` matching, so every stored
    object -- of either kind -- is still parseable as a content address by one rule.

    `base_name` must be a bare slug, exactly as in the JSON store and for the same reason: it can
    reach here from untrusted content, and a name carrying `/` or `..` would place the write outside
    its category directory.

    Like :func:`file_content_hash`, **no production caller**: a service that stores a file also
    records its digest, and doing both from one read means going through
    :func:`read_source_bytes` + :func:`bytes_digest` + :func:`write_bytes_object` instead. Kept as
    the path-taking spelling of the store, and as the surface `test_storage.py` exercises its
    promises through.

    Raises :class:`WorkbenchError`: `invalid-object-name` for a `base_name` that is not a slug,
    `object-unreadable` for a source that cannot be read, and :data:`OBJECT_UNWRITABLE_CODE` for an
    ordinary filesystem failure on the write.
    """
    # Validated before the source is read, so an unusable `base_name` is still reported as
    # `invalid-object-name` rather than as whatever the source happens to do first.
    # `write_bytes_object` checks it again, because it is reachable on its own.
    _require_slug(base_name, "base_name")
    return write_bytes_object(category_dir, base_name, read_source_bytes(source_path))


def write_bytes_object(category_dir: Union[str, Path], base_name: str, payload: bytes) -> Path:
    """Store `payload` in `category_dir` at its own digest, absolute path back.

    :func:`write_file_object` is this function over a file it reads for the caller; this spelling
    exists for the caller that has **already** read those bytes (`session declare`, which hashes
    them into the declaration document it writes beside the object). Storing the very bytes that
    were hashed is what makes the recorded digest and the stored object's name two statements about
    one read rather than two.

    Every promise :func:`write_file_object` documents is made here -- it is the same code -- and the
    only refusals are `invalid-object-name` for a `base_name` that is not a slug and
    :data:`OBJECT_UNWRITABLE_CODE` for a filesystem failure on the write.
    """
    _require_slug(base_name, "base_name")

    directory = _category_directory(category_dir)
    digest_hex = hashlib.sha256(payload).hexdigest()
    path = directory / f"{base_name}-{digest_hex}.{FILE_OBJECT_EXT}"

    try:
        # A byte comparison for the same reason the JSON store uses one: the bytes this call would
        # write *are* the check, so identical content is not rewritten and corrupted content is.
        if _filesystem.exists(path) and _filesystem.read_bytes(path) == payload:
            return path
    except OSError:
        pass

    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkbenchError(
            code=OBJECT_UNWRITABLE_CODE,
            message=f"cannot create the directory for tracked object {path}: {exc}",
            location=path.name,
        ) from exc
    _atomic_write_bytes(path, payload, code=OBJECT_UNWRITABLE_CODE, location=path.name)
    return path


def read_file_object(path: Union[str, Path]) -> bytes:
    """Load one raw-bytes object, verifying its bytes against its own filename. Never returns
    unverified bytes.

    The counterpart of :func:`read_content_addressed_object`, with the one difference that matters:
    the digest is taken over the file's bytes rather than over a re-serialization of what was
    parsed, because there is nothing to parse and nothing this module is entitled to interpret.

    Raises :class:`WorkbenchError` for a path that is not content-addressed at all
    (`content-address-invalid`), an unreadable file (`object-unreadable`), and bytes whose digest
    differs from the hash embedded in the filename (`content-hash-mismatch`) -- an out-of-band edit,
    a torn write, or bit rot, exactly as on the JSON side.

    The two stores are not crossable in the direction that could hide a corruption: a
    human-formatted JSON document stored here is named for the digest of its *bytes*, so
    :func:`read_content_addressed_object` re-hashing its canonical serialization reports
    `content-hash-mismatch`. The other direction is not an error, and correctly so -- a JSON object
    file holds exactly `canonical_json_bytes(content)` and its name carries the digest of those very
    bytes, so "what are these exact bytes" has a true answer. What comes back is the serialization
    rather than the tree: a caller that wanted the tree reached for the wrong reader, which is that
    caller's bug and not a corrupt object for this module to report.
    """
    path = Path(path)
    # Bound once and reused for the digest below, exactly as the counterpart this function names
    # does: two matches of one name are two chances for them to be matches of different things.
    match = _CONTENT_ADDRESS_PATTERN.match(path.name)
    if match is None:
        raise WorkbenchError(
            code="content-address-invalid",
            message=(
                f"{path.name!r} is not a content-addressed object name "
                "(expected '<base_name>-<64 hex>.<ext>')"
            ),
            location=path.name,
        )

    try:
        payload = _filesystem.read_bytes(path)
    except OSError as exc:
        raise WorkbenchError(
            code="object-unreadable",
            message=f"cannot read tracked object {path}: {exc}",
            location=path.name,
        ) from exc

    actual = hashlib.sha256(payload).hexdigest()
    expected = match.group("hash")
    if actual != expected:
        raise WorkbenchError(
            code="content-hash-mismatch",
            message=(
                f"tracked object {path} holds bytes hashing to {actual}, but its path claims "
                f"{expected}; the file has been modified out of band, is corrupt, or was written "
                "through the JSON store rather than this one"
            ),
            location=path.name,
        )
    return payload


def atomic_replace_manifest(
    root: Union[str, Path], manifest_name: str, new_manifest: Mapping
) -> None:
    """Replace `root/manifest_name` with `new_manifest`, atomically.

    `manifest_name` is the governing layout's own `manifest_name` -- `workspace.yaml` for an M2Da
    workspace, `session.yaml` for an M3A-1 assessment session. It is a parameter rather than a
    module constant because there is now more than one manifest-governed root and exactly one
    commit protocol: a writer that knew only `workspace.yaml` would have written a session's state
    into a file no session ever reads.

    The new manifest is serialized into a same-directory temp file, flushed and `fsync`ed, then
    `os.replace`d over the target -- so a reader either sees the whole old manifest or the whole new
    one, never a blend, and a crash anywhere before the `os.replace` leaves the old manifest exactly
    as it was. Same directory is not incidental: `os.replace` is only atomic within one filesystem.

    Keys are emitted in the caller's insertion order (`sort_keys=False`), matching this repo's
    existing YAML-writing convention (`tools/harness/expected.py`,
    `tools/harness/epb_manifest_builder.py`), so the manifest reads in its documented field order
    rather than alphabetically.

    Serialization happens **before** the target is touched, so a manifest that cannot be emitted at
    all leaves the old one byte-for-byte in place -- which matters more here than anywhere else in
    the workbench, because this call *is* `commit.commit_workspace_change`'s commit point.

    The `workspace-manifest-invalid` / `workspace-manifest-unwritable` codes it raises are shared by
    every manifest-governed root, unchanged from M2Da: a session is a workspace in M2Da's sense, and
    one condition answering to two codes depending on which root noticed it would be worse than a
    code whose name predates the second root. The `location` names the actual manifest.
    """
    if not isinstance(new_manifest, Mapping):
        raise WorkbenchError(
            code="workspace-manifest-invalid",
            message=(
                f"the manifest written to {manifest_name} must be a mapping, got "
                f"{type(new_manifest).__name__}"
            ),
            location=manifest_name,
        )

    root = Path(root)
    try:
        body = yaml.safe_dump(
            dict(new_manifest), sort_keys=False, default_flow_style=False, allow_unicode=True
        )
    # The YAML **emitter** is the shallowest recursive stage in the whole workbench -- it burns
    # several frames per nesting level and gives out near 330 levels, well below the
    # `errors.MAX_NESTING_DEPTH` that every other stage admits. So a `last_operation.detail` that
    # `commit._operation_issues` validated, that `canonical_json_bytes` encoded and that the new
    # manifest's own schema check walked can still exhaust the stack here, at the commit point, as
    # the `RecursionError` no caller catches. `detail` is free-form and reaches the commit protocol
    # from services that assemble it (and, through `repair_workspace`, from a published freeze
    # record -- untrusted content), so this is reachable, not theoretical. Reported as the manifest
    # problem it is, before anything is written: `commit_workspace_change` already converts a
    # `WorkbenchError` from this call into a failed `Result` with the workspace untouched.
    # (`yaml.YAMLError` for the same reason -- a value the emitter has no representer for -- rather
    # than leaving one exception class translated and its sibling not.)
    except (yaml.YAMLError, RecursionError) as exc:
        raise WorkbenchError(
            code="workspace-manifest-invalid",
            message=(
                f"{manifest_name} for {root} cannot be serialized as YAML and so cannot be "
                f"committed: {exc}"
            ),
            location=manifest_name,
        ) from exc

    # Emitting without error is not the same as emitting *recoverably*. `yaml.safe_dump` writes
    # U+0085 (NEL) into a quoted scalar raw, and `yaml.safe_load` -- for which it is a line break --
    # folds it back to a space, so the value read out of the manifest is not the value written into
    # it. Silently, and at the one place in the workbench where that matters most: `last_operation`
    # is the record the audit trail is supposed to mirror field for field, and a manifest that
    # quietly disagrees with its own audit entry is exactly the evidence the commit precondition
    # exists to check. `commit._operation_issues` refuses those characters at the source, so nothing
    # should reach here carrying one; this is the emitter's own half of that guarantee, stated where
    # the emitter is, so a future field or a future caller cannot reintroduce the divergence without
    # the commit point refusing. Reading back a manifest this call just produced is cheap (it is a
    # small document) and it runs **before** the target is touched, so a failure leaves the old
    # manifest byte-for-byte in place, like every other failure here.
    try:
        reloaded = yaml.safe_load(body)
    except (yaml.YAMLError, RecursionError) as exc:  # pragma: no cover - safe_dump emitted it
        raise WorkbenchError(
            code="workspace-manifest-invalid",
            message=(
                f"{manifest_name} for {root} was emitted as YAML that cannot be read back "
                f"and so cannot be committed: {exc}"
            ),
            location=manifest_name,
        ) from exc
    if reloaded != dict(new_manifest):
        raise WorkbenchError(
            code="workspace-manifest-invalid",
            message=(
                f"{manifest_name} for {root} does not survive its own YAML round trip -- "
                "some value would be read back changed (a line-separator character folded to a "
                "space, typically) -- so committing it would leave the manifest disagreeing with "
                "the audit entry that records the same operation"
            ),
            location=manifest_name,
        )

    _atomic_write_bytes(
        root / manifest_name,
        body.encode("utf-8"),
        code=WORKSPACE_MANIFEST_UNWRITABLE_CODE,
        location=manifest_name,
    )


def _atomic_write_bytes(target: Path, payload: bytes, *, code: str, location: str) -> None:
    """Write `payload` to `target` atomically, in this module's own error vocabulary.

    The protocol itself -- same-directory temp file, `flush`/`fsync`, `os.replace`, temp file
    cleaned up on any failure -- lives in :mod:`tools.assessment._atomic_write`, shared with
    `arxml/record.py`, which needs the identical guarantees for the record it commits. What stays
    here is the translation: every `OSError` that protocol can produce becomes a
    :class:`WorkbenchError` carrying `code`/`location`. That is the module's contract with the
    service layer -- this module raises `WorkbenchError` and nothing else, so a read-only workspace
    or a full disk becomes an issue the caller reports rather than an exception that escapes the
    public boundary (see :data:`OBJECT_UNWRITABLE_CODE`). Non-`OSError` failures -- a test's
    injected crash, `KeyboardInterrupt` -- still propagate unchanged, because they are not
    filesystem conditions to report.
    """
    try:
        atomic_write_bytes(target, payload)
    except OSError as exc:
        raise _unwritable(code, location, target, exc) from exc


def _unwritable(code: str, location: str, target: Path, exc: OSError) -> WorkbenchError:
    """The one spelling of "this workbench write failed for an ordinary filesystem reason"."""
    return WorkbenchError(
        code=code,
        message=f"cannot write {target}: {exc}",
        location=location,
    )
