"""`yaml.safe_load` for documents from outside, which fails with a `yaml.YAMLError` and nothing else.

PyYAML lets the errors of the conversions it calls through. `2020-99-99` looks like a date, so it is
handed to `datetime.date`, which raises a bare `ValueError`; `!!bool maybe` is a `KeyError`, an empty
`!!int` an `IndexError`, `"\\UFFFFFFFF"` an `OverflowError` out of the scanner. None of them is a
`yaml.YAMLError`, so each would cross every boundary that handles a document that cannot be read.
Here each is one, at the parse.

Python limits how many digits `int` and `str` convert to each other. A number past the limit is one
more such error, and a hexadecimal one is read and raises it later, wherever the document is first
written or quoted. It is refused at the parse as well. Every supported version has the limit, but a
user can switch it off (`PYTHONINTMAXSTRDIGITS=0`), and then the number is read as it stands.

`RecursionError` is not renamed: every boundary handles it beside `yaml.YAMLError`.

A leaf helper beside `_filesystem.py`: `arxml/`, `compare/`, `workbench/` and the core read such
documents.
"""

from __future__ import annotations

import sys
from typing import Any, Optional, Union

import yaml

#: What the interpreter says in the `ValueError` of the digit limit, and in no other.
_DIGIT_LIMIT = "integer string conversion"


class SafeLoader(yaml.SafeLoader):
    """`yaml.SafeLoader`, with the one kind of error this module's docstring describes."""

    #: Where the scalar constructed last stands. `None` while the document is still being scanned.
    _constructing: Optional[yaml.Mark] = None

    def construct_scalar(self, node: Any) -> Any:
        self._constructing = node.start_mark
        return super().construct_scalar(node)

    def get_single_data(self) -> Any:
        # Around the whole document and not around each constructor: the scanner converts too. One
        # frame in all, so the depth that can be read stays what it was.
        try:
            return super().get_single_data()
        except (yaml.YAMLError, RecursionError, MemoryError):
            raise
        except Exception as exc:  # nothing but PyYAML and its conversions run in there
            problem = (
                "an integer with too many digits"
                if _DIGIT_LIMIT in str(exc)
                else "a value that cannot be read as what it is written as"
            )
            raise yaml.constructor.ConstructorError(
                None, None, problem, self._constructing or self.get_mark()
            ) from exc


def _construct_int(loader: SafeLoader, node: yaml.nodes.ScalarNode) -> int:
    value: int = loader.construct_yaml_int(node)
    if hasattr(sys, "get_int_max_str_digits"):
        # A hexadecimal number has no limit when it is read, only when it is written.
        str(value)
    return value


SafeLoader.add_constructor("tag:yaml.org,2002:int", _construct_int)


def safe_load(document: Union[str, bytes]) -> Any:
    """`yaml.safe_load` through :class:`SafeLoader`, for a document that was read already."""
    return yaml.load(document, Loader=SafeLoader)
