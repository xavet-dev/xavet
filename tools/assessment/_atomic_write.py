"""Shared all-or-nothing file-write primitive for `tools.assessment`-internal modules.

`workbench/storage.py`'s `_atomic_write_bytes` (M2Da) and `arxml/record.py`'s `write_record`
(M3B-1a) both need the same protocol -- write to a temp file in the *same directory*, `flush`,
`fsync`, then `os.replace` it over the target, cleaning the temp file up on any failure -- so this
module is the single internal implementation both import, following this repo's underscore-prefixed
internal-module convention (`tools/assessment/_canonical_json.py` is the established precedent: a
low-level helper imported by five `tools/assessment/*` modules and by four under `workbench/`).

It lives here rather than in `storage.py` for the reason `_canonical_json.py` does not live in its
first caller either: `arxml/` importing a workbench *service* module would invert a dependency this
package deliberately has no part in, while both importing a leaf helper inverts nothing.

**The exception is the caller's, not this module's.** The two callers translate a filesystem failure
into two different types on purpose -- `storage.py` raises `WorkbenchError` and nothing else, because
a bare `OSError` escaping it would cross the service boundary untranslated; `record.py` raises
`RecordError`, naming only the file's own name, because an `OSError`'s text carries the absolute path
it failed on and that message travels into console output. So this function raises the `OSError`
itself and each caller wraps it in one `except` clause: the primitive owns the protocol, the caller
owns the vocabulary and whether the original is chained.

What is guaranteed regardless of how it fails: no temp file survives. A raised exception leaves the
directory exactly as it was found -- minus nothing, plus nothing -- rather than littering it with
partial writes a later listing would have to explain. Non-`OSError` failures (a test's injected
crash, `KeyboardInterrupt`) propagate unchanged after that cleanup, because they are not filesystem
conditions for a caller to report.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def atomic_write_bytes(target: Path, payload: bytes) -> None:
    """Write `payload` to `target` via a same-directory temp file plus `os.replace`.

    Same directory deliberately: `os.replace` is atomic only within one filesystem, and a temp file
    in the system temp directory can be on another one. The parent directory must already exist --
    creating it is a decision about where output goes, which belongs to the caller that was given
    the path.

    Raises `OSError` for every filesystem failure this can meet: opening the temp file, writing it,
    `fsync`ing it, and renaming it over the target.
    """
    directory = target.parent
    handle = tempfile.NamedTemporaryFile(
        dir=str(directory), prefix=f".{target.name}.", suffix=".tmp", delete=False
    )

    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temp_path), str(target))
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise
