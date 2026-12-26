"""The one way this package reads a YAML input somebody else may have written.

Four of `compare`'s inputs are small YAML documents -- the identity map, the architecture-join
configuration, the fact manifest, and the contract, policy and validation record `comparison.py`
reads -- and every one of them can arrive from the party being assessed alongside the export it
describes. Each grew its own reader, and the readers drifted in the three places a reader can:

* the **byte bound**. `loading.read_bounded_bytes` exists so that nothing here reads an input of
  unknown size; the fourth reader (`expected._regenerate`'s manifest) was still calling
  `read_text()`, in the same function body as a reader that was not.
* the **catch tuple**. Input nested past the interpreter's recursion limit raises `RecursionError`,
  which is a `RuntimeError` and not a `yaml.YAMLError`; three readers were taught that in one
  commit and the fourth was not, and an uncaught one is exit 3 and a traceback where the CLI
  documents exit 1 and a named refusal.
* the **sentence**. Three refusals said "is not valid YAML", "is not valid YAML" and "is not valid
  UTF-8 YAML" about the same condition, and three of five wrapped a `LoadError` printing only its
  `detail` -- dropping the `reason`, which is the closed vocabulary an operator actually matches on.

So the sequence is written once, here, and every caller supplies only what is genuinely its own:
the exception class it refuses with, the two reason constants from its own closed vocabulary, and
the label a message names the document by. Nothing in this module knows what any of those mean,
which is what keeps it below `identity.py` in the package's import order and free of every module
in it.

A refusal names the file's own **name** and nothing more. An `OSError`'s text carries the absolute
path it failed on, and every message here travels into console output and from there into evidence
bundles, where it would name the operator's filesystem.

`SafeLoader` rather than the default one: the content is untrusted, and constructing arbitrary
Python objects out of it is never allowed. Safe, here, is also narrower than PyYAML's own -- see
:class:`_AliasFreeLoader`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Union

import yaml

from tools.assessment import _yaml_loading
from tools.assessment.arxml import loading as loading_module


class _AliasFreeLoader(_yaml_loading.SafeLoader):
    """The package's `SafeLoader`, minus the one YAML feature that makes a tiny document expensive.

    PyYAML *shares* an aliased node rather than copying it, so a document whose every anchor is
    referenced nine times parses to a small object **graph** -- a DAG -- in microseconds. Everything
    downstream of the parse walks that graph as a **tree**: `assessment_schema.validate_data` calls
    `iter_errors`, which descends into each of the nine references separately, and `json.dumps`
    would serialize each separately too. So the work is 9**levels while the input grows one ~46-byte
    line per level. Measured through `identity.read_identity_map` on this interpreter: 0.03 s at
    five levels (372 bytes), 0.06 s at six, 0.40 s at seven, 4.08 s at eight (540 bytes) -- roughly
    ten times per added line, with the 8 MiB byte cap leaving room for as many lines as anyone
    likes. That is a denial of service out of an input smaller than this docstring.

    Neither of the two bounds already in this module reaches it. `read_bounded_bytes` bounds the
    bytes, and this one is tiny. The `RecursionError` catch below bounds textual nesting, and an
    alias bomb is two levels deep. The cost is not at the parse at all, which is why a review pass
    that measured a million-node bomb at 0.00 s parsed concluded, correctly about the parser and
    wrongly about the verb, that there was nothing here.

    Refusing the alias outright is the fix rather than counting expanded nodes, because a node
    budget is a threshold somebody has to pick and defend, and because an alias buys an assessment
    input nothing: all 96 YAML documents committed under `reference/`, `tools/assessment/fixtures/`
    and `tools/assessment/catalog/` parse to byte-identical values with and without this loader --
    not one of them uses an anchor. The refusal is raised as a `ConstructorError`, which **is** a
    `yaml.YAMLError`, so it lands on each caller's existing `not_yaml` reason with no new term in
    any of the four closed vocabularies and no caller change at all.
    """

    def compose_node(self, parent, index):
        event = self.peek_event()
        if isinstance(event, yaml.events.AliasEvent):
            raise yaml.constructor.ConstructorError(
                None,
                None,
                "a YAML alias is not permitted in an assessment input",
                event.start_mark,
            )
        return super().compose_node(parent, index)


def read_yaml_document(
    path: Union[str, Path],
    *,
    error: type[Exception],
    unreadable: str,
    not_yaml: str,
    label: str,
) -> tuple[bytes, Any]:
    """`path`'s bytes and the document they parse to, or `error` under one of the two reasons.

    Returns both halves because a caller that digests what it read -- `comparison.py` hashes every
    input into the result -- must hash the **same bytes** it parsed. A second `read_bytes()` for the
    digest would describe a file edited between the two reads by a digest of neither version.

    `error` is constructed as `error(reason, detail)`, which is the shape every refusal class in
    this package takes. It is passed in rather than chosen here because the class is precisely the
    part that is the caller's: `IdentityMapError` and `ExpectedProjectionError` name closed
    vocabularies of their own, and a module that imported them to switch between them would be a
    module that had to be edited every time a fifth input was added.
    """
    source = Path(path)
    try:
        data = loading_module.read_bounded_bytes(source)
    except loading_module.LoadError as exc:
        # `reason -- detail` rather than the detail alone. The reason is the closed set an operator
        # greps for and a script matches on; the detail is the sentence that explains it. Three of
        # this package's five refusal paths printed only the second, so the same underlying refusal
        # was machine-readable through some inputs and not through others.
        raise error(
            unreadable,
            f"the {label} at {source.name} could not be read: {exc.reason} -- {exc.detail}",
        ) from None
    try:
        return data, yaml.load(data.decode("utf-8"), Loader=_AliasFreeLoader)
    # Two bounds meet here, and between them they are what makes "every document this function
    # returns is one the schema validator and the JSON encoder can walk" true. Neither covers the
    # other, and the byte cap above covers neither.
    #
    # * **Depth.** `RecursionError` (not a `YAMLError`) is what input nested past the interpreter's
    #   recursion limit raises; from here it is unparseable like any other malformed document, and
    #   catching it is what keeps every caller's contract -- its own error class and nothing else --
    #   true for untrusted content. It is caught at the *parse* boundary and
    #   nowhere further in, because the loader burns several Python frames per nesting level and so
    #   gives out long before the schema validator and the JSON encoder do: measured on this
    #   interpreter, the deepest document it returns at all is 494 levels, which
    #   `assessment_schema.validate_data` walks to an ordinary issue and `json.dumps` serializes.
    # * **Aliases.** Depth is not the only way a small document becomes a large walk, and this is
    #   the half the paragraph above used to claim on its own. An alias bomb is two levels deep and
    #   parses in microseconds, because PyYAML shares the aliased node; what it hands back is a DAG
    #   that everything downstream traverses as a tree. `_AliasFreeLoader` refuses it at the parse,
    #   as a `ConstructorError` -- a `YAMLError`, so the tuple below already catches it.
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError) as exc:
        raise error(
            not_yaml, f"the {label} at {source.name} is not valid UTF-8 YAML: {exc}"
        ) from exc
