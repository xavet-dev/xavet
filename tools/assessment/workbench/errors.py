"""Shared result/error DTOs for the assessor workbench application services.

Three types, one contract:

- :class:`Issue` -- one machine-readable problem (`code`), one human-readable `message`, and an
  optional `location` (a workspace-relative path, an `objects` key, a JSON pointer -- whatever
  locates the problem for the reporting layer). Codes are plain strings (`"unaudited-prior-
  operation"`, `"audit-log-unreadable"`, ...) declared by the module that raises them, deliberately
  not a closed enumeration here: the workbench's issue vocabulary grows per task, and centralizing
  it would make every later module edit this one.
- :class:`Result` -- what **every** public application-service function returns instead of raising.
  `ok` is a *derived* property, never a stored field, so `ok == (issues == ())` holds in both
  directions by construction rather than by discipline.
- :class:`WorkbenchError` -- raised anywhere *below* the public application-service boundary:
  every helper that cannot return a `Result` because it has no meaningful value to return raises
  one instead, and every public service function catches it at its own boundary and calls
  :meth:`WorkbenchError.as_result`. Three of those primitives are singled out throughout the
  workbench's documentation -- `workspace._load_layout`, `WorkspaceLayout.path_for` and
  `storage.read_content_addressed_object` -- not because they are the only raisers, but because
  they are the ones the CLI's top-level guard (`cli/main._invoke`) explicitly backstops: they are
  reachable from a handler through several call paths, so an escape is plausible enough to be worth
  converting rather than crashing on. An uncaught one maps to exit code 1.

Both DTOs are frozen dataclasses and round-trip through **plain JSON** (`to_json`/`from_json`, no
custom encoder). That is what lets the CLI's `--format json` emit exactly the underlying `Result`'s
JSON, and lets M2Db's stdio protocol carry these objects across a process boundary without
introducing a second, drifting wire shape.

`Result.data` is always a plain JSON tree (dict/list/str/int/float/bool/None) by construction --
callers convert dataclasses, `Path`s, tuples and the like before handing them over. This module
does not police that on every return: the trees involved are whole assessment plans and
reference-input payloads, and walking each one on every return would cost more than the class of
bug it catches, which the round-trip tests in `test_workbench_errors.py` (and every service test
asserting exact `Result.data` JSON) already catch at development time.

What it does provide is :func:`json_tree_defect`, the one check applied at every boundary where a
tree arrives from *outside* the workbench's own construction and would otherwise flow into a
`Result` (or onto a content address) unexamined. The full set, so a later reader can see it is
closed rather than sampled:

- `workspace._load_layout` -- the YAML manifest (`workspace-manifest-invalid`);
- `frozen_bundle._frozen_bundle_record` -- `frozen/freeze-record.json`, which is not only reported but
  *adopted* by `repair_workspace` as freeze provenance (`frozen-bundle-invalid`);
- `storage.content_digest` -- every content-addressed object, on write and on the re-hash of every
  read, which is what covers the profile, the reference material and every generated artifact
  (`object-not-serializable`);
- `audit.read_audit_log` -- each log line (`audit-entry-invalid`);
- `lock._read_holder` -- the lock file's holder record, echoed by `validate_workspace`
  (`workspace-lock-unreadable`);
- `commit._operation_issues` -- the operation record, the one *write*-side boundary of the set: it
  is what keeps a non-strict `detail` out of `workspace.yaml` and the audit log at the source,
  rather than leaving the read-side guards above to catch it on the way back out
  (`operation-invalid`).

Each call site reports the defect under its own existing issue code; the shared part is *what
counts as a plain JSON tree*, which must not drift between them.

**Where in a boundary this runs is part of the check, not a detail of it.** This function is
iterative and returns cleanly at any depth, but every other stage of a boundary -- schema
validation, canonical-JSON encoding, YAML emission, deep-copying -- recurses, and each has its own
depth at which it raises `RecursionError` instead of answering. A guard placed after a stage that
gives out earlier than the boundary's *parser* does is unreachable for exactly the trees it exists
to catch, which is not a weaker check but no check at all. So it runs **first**, before anything
else touches the tree, everywhere the parser above it is `parse_json` (`read_audit_log`,
`frozen_bundle._frozen_bundle_record`, `commit._operation_issues`) or where there is no parser at all
(`storage.content_digest`, `lock._read_holder`). `workspace._load_layout` runs it **last**, purely so
its two earlier messages can name the specific YAML-only value that produced them -- and that
inversion is safe there without any claim about relative depths, because both stages it runs behind
translate their own `RecursionError` where they run (:func:`validate_tree` and the encoder's
`except (TypeError, ValueError, RecursionError)`), so neither can silently skip past this guard.

**How deep a tree may be is this program's rule, not the interpreter's.** The C code of the JSON
codec stops near 1000 levels on Python 3.11 and accepts tens of thousands on 3.14, so a rule that
waits for its `RecursionError` gives two answers to one document. :data:`MAX_NESTING_DEPTH` is the
one limit, and it is applied at the stages whose own limit moved: :func:`parse_json` is the only way
a workbench module parses JSON it did not write, and :func:`refuse_deep_tree` stands before the
schema validator and before the two encoders that no validator precedes (`storage.content_digest`,
`framing.encode_frame`). Both raise :class:`NestingTooDeep`, a
`RecursionError`, so a boundary reports it with the handler and the code it always had. The handlers
stay for the stages written in Python (`yaml`, `copy.deepcopy`), which give out below the limit, and
within a level of the same depth on every version.

Running first is necessary but never sufficient: it answers "can JSON *represent* this tree?", not
"can a recursive consumer *reach the bottom* of it?". A tree of plain nested objects that every
parser here accepts can still exhaust the stack inside `jsonschema.iter_errors`, `yaml.safe_dump` or
`copy.deepcopy`. Each of those stages therefore carries its own `RecursionError` translation at the
point it runs, and for the schema validator -- by far the most-repeated of them -- that translation
lives in exactly one place: :func:`validate_tree`.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Union, cast

from tools.assessment import schema

#: The `ValidationIssue.validator` :func:`validate_tree` reports a depth failure under. A validator
#: kind of its own, not `"type"` or `"required"`, because nothing about the document's *shape* was
#: established: the walk never reached the bottom.
RECURSION_DEPTH_VALIDATOR = "recursion-depth"

#: How many objects and arrays may stand inside one another in a document, the outermost included.
#: The deepest document in this repository has 10 levels. The value is `arxml.loading`'s for XML,
#: and about half of what Python 3.11 can walk, so a caller that is itself deep in the stack does not
#: meet the interpreter's limit first.
MAX_NESTING_DEPTH = 512

#: What decides the nesting of a JSON text: a quote and a bracket, and an escaped character so that
#: it is taken for neither.
_JSON_STRUCTURE = re.compile(r'\\.|["\[\]{}]', re.DOTALL)


class NestingTooDeep(RecursionError):
    """A document nested deeper than :data:`MAX_NESTING_DEPTH`.

    A `RecursionError`, because it stands for the one that Python 3.11 raises for a document about
    twice as deep, and every boundary handles that one.
    """

    def __init__(self) -> None:
        super().__init__(f"nested deeper than {MAX_NESTING_DEPTH} levels")


def parse_json(text: str, *, parse_constant: Optional[Callable[[str], Any]] = None) -> Any:
    """`json.loads` for a text from outside, with :data:`MAX_NESTING_DEPTH` as its limit.

    **The only way a `workbench/` module parses JSON it did not write.** Raises
    :class:`NestingTooDeep` for a text nested deeper, and what `json.loads` raises for the rest.

    The limit is taken from the text, before it is parsed: afterwards it is too late to protect the
    parser, whose own limit depends on the Python version.
    """
    # Counting is fast, and a text with few brackets in all cannot be a deep one.
    if text.count("[") + text.count("{") > MAX_NESTING_DEPTH:
        depth = 0
        in_string = False
        for match in _JSON_STRUCTURE.finditer(text):
            token = match.group()
            if token == '"':
                in_string = not in_string
            elif in_string:
                continue
            elif token in ("[", "{"):
                depth += 1
                if depth > MAX_NESTING_DEPTH:
                    raise NestingTooDeep
            elif token in ("]", "}"):
                depth -= 1
    return json.loads(text, parse_constant=parse_constant)


def refuse_deep_tree(value: Any) -> None:
    """Raise :class:`NestingTooDeep` when `value` is nested deeper than :data:`MAX_NESTING_DEPTH`.

    Iterative, and each container is measured once however many places share it, so a YAML document
    that repeats one anchor many times costs no more than its text. A cycle is not judged here:
    :func:`json_tree_defect` names it.
    """
    # The container is kept beside its height: an `id` means nothing once its object is gone.
    heights: dict[int, tuple[Any, int]] = {}
    open_containers: set[int] = set()
    # One frame per container on the current path: the container, its children still to visit, and
    # the height of the tallest child seen.
    path: list[list[Any]] = []

    def visit(node: Any) -> int:
        """The height of `node` when it is known, or 0 after a frame was opened for it."""
        if not isinstance(node, (Mapping, list, tuple)) or id(node) in open_containers:
            return 0
        _, height = heights.get(id(node), (None, 0))
        if height == 0:
            open_containers.add(id(node))
            path.append([node, iter(node.values() if isinstance(node, Mapping) else node), 0])
        if len(path) + height > MAX_NESTING_DEPTH:
            raise NestingTooDeep
        return height

    visit(value)
    while path:
        frame = path[-1]
        child = next(frame[1], _EXHAUSTED)
        if child is not _EXHAUSTED:
            frame[2] = max(frame[2], visit(child))
            continue
        path.pop()
        open_containers.discard(id(frame[0]))
        heights[id(frame[0])] = (frame[0], frame[2] + 1)
        if path:
            path[-1][2] = max(path[-1][2], frame[2] + 1)


def validate_tree(
    document: Any, schema_name: str, *, source_label: str
) -> schema.SchemaValidationResult:
    """`schema.validate_data`, with a tree too deep to walk translated into an issue.

    **The only way any `workbench/` module validates a document**, and the reason is the family this
    module's docstring describes. `jsonschema` walks an instance *recursively*, so a tree nested
    past :data:`MAX_NESTING_DEPTH` is refused before it, and one that still exhausts the stack
    inside `iter_errors` raises `RecursionError` rather than reporting -- and `RecursionError` is a
    `RuntimeError`, so it is exactly the one exception that crosses every `except (TypeError,
    ValueError)`, every `except WorkbenchError`, and therefore every public application-service
    boundary, untranslated.

    Workspace content is untrusted and so is every document a caller hands a service, so
    "too deep to walk" is an ordinary property of the document, reported like any other. It is
    reported *as a schema-validation failure* -- a not-ok :class:`~tools.assessment.schema.
    SchemaValidationResult` carrying one issue under :data:`RECURSION_DEPTH_VALIDATOR` -- rather than
    as a distinct return value or a new exception, so every call site keeps its existing
    `if not validation.ok:` branch, its own issue code and its own message wording. Each boundary
    already owns a sentence for "the thing you handed me is not a valid X"; a tree that cannot be
    validated is not a valid X, and inventing a parallel vocabulary per site is what let this family
    regrow three times.

    Callers pass a schema **name**; the inline-dict form `validate_data` also accepts has no user
    here, and requiring a name is what keeps the reported `schema_name` meaningful on the failure
    path, where no schema was ever resolved.

    Note what this does **not** cover. It is the guard for one recursive stage -- the validator. The
    other stages a boundary runs (`canonical_json_bytes`, `yaml.safe_dump`, `copy.deepcopy`)
    each give out at their own depth, the last two *earlier* than the validator,
    and each carries its own translation where it runs. `test_workbench_errors.py` pins the ordering
    that follows from that.
    """
    try:
        refuse_deep_tree(document)
        return schema.validate_data(document, schema_name, source_label=source_label)
    except RecursionError as exc:
        return schema.SchemaValidationResult(
            schema_name=schema_name,
            source_label=source_label,
            issues=[
                schema.ValidationIssue(
                    location="<root>",
                    message=(
                        "nested too deeply for the schema validator to walk, so nothing about "
                        f"this document's structure could be established: {exc}"
                    ),
                    validator=RECURSION_DEPTH_VALIDATOR,
                )
            ],
        )


#: What :func:`json_tree_defect`'s child iterators return once drained. A private sentinel rather
#: than `None`, because `None` is itself a legal JSON value and would be indistinguishable from a
#: `null` element if the iterators ever yielded bare values instead of `(label, item)` pairs.
_EXHAUSTED = object()


def json_tree_defect(value: Any) -> Optional[str]:
    """Describe the first way `value` is not a plain JSON tree, or `None` when it is one.

    "Plain JSON tree" means what a *strict* JSON reader accepts: objects keyed by strings, arrays,
    strings, booleans, `null`, and **finite** numbers. Nothing else -- and in particular nothing
    that `json.dumps` accepts only because of its own defaults, which is why this exists rather than
    a bare "does it serialize?" round trip:

    - `json.dumps` defaults to `allow_nan=True` and emits the bare tokens `NaN`, `Infinity` and
      `-Infinity`, which are **not JSON** (RFC 8259 has no literal for them). Python's own
      `json.loads` reads them back, so a Python-to-Python round trip proves nothing; a strict parser
      on the far side of M2Db's stdio protocol rejects the payload outright.
    - `json.dumps` silently *stringifies* `int`/`float`/`bool`/`None` object keys, so a mapping
      keyed by `1` serializes as `{"1": ...}`. What the consumer reads back is then not what the
      workspace held, and the change is invisible at the point it happens.

    Both are reachable from untrusted workspace content: YAML's `.nan`/`.inf` and its
    unquoted-integer keys survive every schema this repo has, because `last_operation.detail` is
    deliberately open, and `json.loads` accepts `NaN`/`Infinity` in a hand-written object file.

    Cycles and non-JSON types (`bytes`, `datetime.date`, sets, dataclasses, `Path`) are reported
    too, so this is a *complete* answer on its own and safe to call before any serialization
    attempt. The walk is iterative rather than recursive and tracks the containers open on the
    current path, so neither a tree nested past the interpreter's recursion limit nor a YAML
    anchor/alias cycle can turn this check into the `RecursionError` (or the hang) it exists to
    prevent. `tuple` counts as an array, matching `json.dumps`.

    Returns a message fragment naming the offending path (`$.last_operation.detail.n`), meant to be
    embedded in the caller's own message under the caller's own issue code -- this function coins
    no codes, because each boundary already has one for "the thing you handed me is malformed".
    """
    # Two frame kinds share one explicit stack, told apart by whether `children` is `None`:
    #
    # - a *value* frame `(path, node, None)` -- one node still to be classified;
    # - a *container* frame `(path, node, iterator)` -- a mapping or array already recognized, whose
    #   iterator is drained one child at a time. The frame stays on the stack for as long as
    #   anything below `node` is still being visited, and `open_containers` is cleared when it is
    #   popped. That is what keeps `open_containers` the set of containers on the *current* path
    #   rather than every container ever seen: a shared (but acyclic) subtree must not be mistaken
    #   for a cycle.
    #
    # The iterator is what bounds the memory this walk costs. Materializing a child frame per
    # element would make a single wide container -- an untrusted object with a million keys, whose
    # *first* value is already invalid -- pay for every sibling before the defect is even reached;
    # pulling children one at a time makes the stack O(depth), not O(size). It stays iterative for
    # the reason the docstring gives: recursion here would turn a deeply nested hostile tree into
    # the `RecursionError` this function exists to prevent.
    pending: list[tuple[str, Any, Any]] = [("$", value, None)]
    open_containers: dict[int, str] = {}

    while pending:
        path, node, children = pending[-1]

        if children is not None:
            entry = next(children, _EXHAUSTED)
            if entry is _EXHAUSTED:
                pending.pop()
                open_containers.pop(id(node), None)
                continue
            label, item = cast(Any, entry)
            if isinstance(node, Mapping):
                if not isinstance(label, str):
                    return (
                        f"{path} has the non-string key {label!r} ({type(label).__name__}); JSON "
                        "object keys are strings, and Python's encoder would silently stringify "
                        "it, so what a consumer reads back is not what was stored"
                    )
                pending.append((f"{path}.{label}", item, None))
            else:
                pending.append((f"{path}[{label}]", item, None))
            continue

        pending.pop()

        if node is None or isinstance(node, (bool, str)):
            continue
        if isinstance(node, float):
            if math.isfinite(node):
                continue
            return (
                f"{path} is the non-finite number {node!r}, which JSON has no literal for; "
                "Python's encoder would write the bare token "
                f"{'NaN' if node != node else ('Infinity' if node > 0 else '-Infinity')}, "
                "which a strict JSON reader rejects"
            )
        if isinstance(node, int):
            continue

        if isinstance(node, Mapping):
            if id(node) in open_containers:
                return f"{path} is a circular reference back to {open_containers[id(node)]}"
            open_containers[id(node)] = path
            pending.append((path, node, iter(node.items())))
            continue

        if isinstance(node, (list, tuple)):
            if id(node) in open_containers:
                return f"{path} is a circular reference back to {open_containers[id(node)]}"
            open_containers[id(node)] = path
            pending.append((path, node, iter(enumerate(node))))
            continue

        return f"{path} is a {type(node).__name__}, which JSON cannot represent"

    return None


@dataclass(frozen=True)
class Issue:
    """One problem found by a workbench operation.

    `code` is a stable, machine-readable slug the CLI/protocol layers and tests match on; `message`
    is the human-readable explanation; `location` is an optional pointer at *where* the problem is
    (a workspace-relative path, an `objects` key, ...), empty when the problem is workspace-wide.
    """

    code: str
    message: str
    location: str = ""

    def __post_init__(self) -> None:
        if not self.code:
            raise ValueError("Issue.code must be a non-empty string")
        if not self.message:
            raise ValueError("Issue.message must be a non-empty string")

    def to_json(self) -> dict[str, str]:
        """Return this issue as a plain JSON object."""
        return {"code": self.code, "message": self.message, "location": self.location}

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> Issue:
        """Rebuild an issue from :meth:`to_json`'s output; `location` defaults to `""`."""
        return cls(
            code=payload["code"],
            message=payload["message"],
            location=payload.get("location", ""),
        )


def unique_issues(issues: Iterable[Issue]) -> list[Issue]:
    """The issues, in order, with an exact repeat dropped.

    **One damaged object, one issue** -- `session_view_service.validate_session`'s rule, and a
    property of the `Issue` value rather than of any one service, which is why it lives here beside
    the type it is about. Several views meet one document twice on purpose: an intake is swept once
    for what is bound to each trial and read again as the evidence one checkpoint cites, and a close
    check that judges over two categories folds both readers' failures into its own answer. An
    assessor shown the same refusal twice would read an issue count that overstates the damage.

    Order-preserving and equality-based rather than a `set`: `Issue` is hashable, but the order the
    issues were produced in is the order the reader walked the session in, and an assessor reads it
    as such.
    """
    seen: list[Issue] = []
    for issue in issues:
        if issue not in seen:
            seen.append(issue)
    return seen


def _normalize_issues(issues: Union[Issue, Iterable[Issue], None]) -> tuple[Issue, ...]:
    """Accept one `Issue`, any iterable of them, or `None`, and return a validated tuple."""
    if issues is None:
        return ()
    if isinstance(issues, Issue):
        return (issues,)
    normalized = tuple(issues)
    for entry in normalized:
        if not isinstance(entry, Issue):
            raise TypeError(f"Result.issues entries must be Issue instances, got {entry!r}")
    return normalized


@dataclass(frozen=True)
class Result:
    """The outcome of one workbench application-service call.

    `data` is a plain JSON tree (or `None`); `issues` is the tuple of problems found. There is no
    `ok` field -- :attr:`ok` is derived from `issues`, so a "successful" result carrying issues is
    unconstructible. Build one through :meth:`success`/:meth:`failure` rather than the constructor
    when the intent is explicit; the constructor stays available (and normalizes a list of issues
    to a tuple) for the internal accumulate-then-return pattern.
    """

    data: Any = None
    issues: tuple[Issue, ...] = field(default=())

    def __post_init__(self) -> None:
        object.__setattr__(self, "issues", _normalize_issues(self.issues))

    @property
    def ok(self) -> bool:
        """True exactly when there are no issues."""
        return not self.issues

    @classmethod
    def success(cls, data: Any = None) -> Result:
        """A successful result carrying `data` (a plain JSON tree) and no issues."""
        return cls(data=data)

    @classmethod
    def failure(
        cls,
        issues: Union[Issue, Iterable[Issue]],
        data: Any = None,
    ) -> Result:
        """A failed result carrying at least one issue, and optionally partial `data`.

        `issues` may be a single :class:`Issue` or any iterable of them. An empty iterable is a
        programming error (it would produce an `ok` "failure") and raises `ValueError`.
        """
        normalized = _normalize_issues(issues)
        if not normalized:
            raise ValueError("Result.failure requires at least one Issue")
        return cls(data=data, issues=normalized)

    def to_json(self) -> dict[str, Any]:
        """Return this result as a plain JSON object: `ok`, `data`, `issues`.

        `ok` is emitted for the benefit of consumers reading the payload directly (the CLI's
        `--format json` output, M2Db's protocol), but is never *read back* by :meth:`from_json`,
        which always re-derives it from `issues`.
        """
        return {
            "ok": self.ok,
            "data": self.data,
            "issues": [issue.to_json() for issue in self.issues],
        }

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> Result:
        """Rebuild a result from :meth:`to_json`'s output.

        The payload's `ok` key is ignored on purpose: `ok` is re-derived from `issues`, so a
        garbled or hostile payload claiming success while carrying issues cannot produce an
        internally inconsistent object.
        """
        return cls(
            data=payload.get("data"),
            issues=tuple(Issue.from_json(entry) for entry in payload.get("issues", ())),
        )


class WorkbenchError(RuntimeError):
    """Raised below the public application-service boundary, never across it (module docstring).

    Carries exactly one :class:`Issue`, so the catching public service function can convert it into
    a failed :class:`Result` verbatim (:meth:`as_result`) without inventing a code or message.

    Construct it either from a prebuilt issue (`WorkbenchError(issue=...)`) or from the issue's
    fields (`WorkbenchError(code=..., message=..., location=...)`) -- exactly one of the two forms.
    """

    def __init__(
        self,
        issue: Union[Issue, None] = None,
        *,
        code: Union[str, None] = None,
        message: Union[str, None] = None,
        location: str = "",
    ) -> None:
        supplied_fields = code is not None or message is not None
        if issue is None and not supplied_fields:
            raise ValueError("WorkbenchError requires either an Issue or code/message")
        if issue is not None and supplied_fields:
            raise ValueError("WorkbenchError takes either an Issue or code/message, not both")
        if issue is None:
            if code is None or message is None:
                raise ValueError("WorkbenchError requires both code and message")
            issue = Issue(code=code, message=message, location=location)
        super().__init__(issue.message)
        self.issue = issue

    @property
    def code(self) -> str:
        """This error's issue code."""
        return self.issue.code

    @property
    def location(self) -> str:
        """This error's issue location (empty when workspace-wide)."""
        return self.issue.location

    def as_result(self) -> Result:
        """Convert this error into a failed :class:`Result` carrying its single issue."""
        return Result.failure(self.issue)
