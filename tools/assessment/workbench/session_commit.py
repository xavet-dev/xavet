"""How a recording verb ends: its documents are written, and one commit tracks them.

:func:`commit_documents` is that tail for a verb whose change is a set of JSON documents. It serves
the register verbs of `participant_service`, every verb of `trial_service` and of
`input_checkpoint_service`, `checkpoint_service.record_checkpoint`,
`resolution_service.record_resolution` and `gate_service.record_gate`; the other verbs write and
commit by themselves. What comes before the write stays in the module of the verb, because it
differs between them and its order decides which refusal an assessor sees: the status guard, the
hashes, `commit.prepare_operation`, the schema validation. It does not serve a verb that also stores
raw bytes, as `declaration_service.declare` does.

The store and the commit protocol are called through the `storage` and `commit` module attributes,
as everywhere in this package, so a patch on either reaches this module too.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Optional

from tools.assessment.workbench import commit, session_manifest, storage
from tools.assessment.workbench.errors import Result


def commit_documents(
    root: Path,
    *,
    layout: session_manifest.SessionLayout,
    operation: Mapping[str, Any],
    documents: Mapping[str, tuple[str, Mapping[str, Any]]],
    updated_status: Optional[str] = None,
) -> Result:
    """Write `documents`, commit them under `operation`, and report the session as it is on disk.

    `documents` maps each object name to its `(category, document)`, and they are written in that
    order. `layout` is the one the caller loaded inside its lock, and `operation` the record it has
    already prepared. Without an `updated_status` the session keeps the status it has.

    A refused commit is returned unchanged. Success carries `session`, the descriptor, and
    `objects`, the root-relative path of each document by its object name.

    Called inside the caller's lock and its `except WorkbenchError`: a document that cannot be
    written, and a manifest that cannot be read back, are raised.
    """
    paths = {
        name: storage.write_content_addressed_object(root / category, name, document)
        for name, (category, document) in documents.items()
    }

    result = commit.commit_workspace_change(
        root,
        layout=layout,
        prepared_operation=operation,
        updated_objects=paths,
        updated_status=updated_status,
    )
    if not result.ok:
        return result

    # Re-read from disk rather than reporting the in-memory assumption that produced the manifest.
    # Through the layout loader directly, not through `read_session`: the calling verb is already
    # wrapped by `except WorkbenchError -> as_result()`, so wrapping the failure in a `Result` here
    # only to unwrap it again would be ceremony over a branch that cannot be taken.
    descriptor = session_manifest.session_descriptor(session_manifest._load_layout(root))

    return Result.success(
        {
            "session": descriptor,
            "objects": {name: result.data["objects"][name] for name in documents},
        }
    )
