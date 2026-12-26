"""Scope application service: what the imported SUT profile puts in scope.

One public function, :func:`get_scope_view`, and deliberately nothing else. It reads the workspace's
profile through the shared reader, calls the frozen M2a resolver, and returns what that resolver
returned. The value of this module is entirely in what it *does not* do:

- **No assessment logic.** `scope_resolver.resolve_scope` is the normative answer to "what is in
  scope for this profile", and it is called, never re-derived. This module contributes no filtering,
  no sorting, no summarising and no derived counts -- anything of that kind would be a second,
  drifting definition of scope living in the application layer, where no acceptance fixture would
  ever see it.
- **No renaming.** The resolver's four keys -- `layers_in_scope`, `per_layer_operations`,
  `applicable_criteria`, `applicable_gates` -- are carried out verbatim (:data:`SCOPE_KEYS`). An
  earlier draft of this plan shortened two of them to `criteria`/`gates`; the review that caught it
  is why `test_scope_service.py` asserts the exact key set rather than "some scope data is present".
  The CLI, M2Db's protocol and every downstream consumer read the same names the M2a fixtures and
  `reference_selector.select_scoped_facts` already use.
- **No caching.** Scope is recomputed from the profile on record on **every** call. The profile
  behind a workspace is mutable -- `import_profile` can replace it at any time -- so a cached scope
  is a scope that can silently describe a profile the workspace no longer has. Recomputing is also
  cheap: the resolver is a pure function over an in-memory profile and the frozen catalogs.
- **No lock, no write.** A pure read, like `get_profile_view` and `validate_workspace`: it creates
  nothing (not even the transient lock file), so it is safe against a workspace another operation is
  writing, and it can never be the thing that changes what it reports.

The profile is resolved through `intake_service.load_profile`, never through a second
`objects["sut_profile"]` lookup written here: that reader is where "the object exists, stays inside
the workspace, still hashes to what its own filename claims, and still validates against
`sut-profile.schema.json`" is stated (Task 9), and duplicating the lookup would duplicate the
opportunity to get one of those four checks wrong. `intake_service`, `workspace` and `scope_resolver`
are all called through their **module attributes** for the reason `commit.py` and `intake_service.py`
already document: the tests spy on those attributes, and a `from ... import` binding would silently
defeat the spy.

This module introduces **no issue codes of its own**. Every failure it can report is one its
collaborators already define -- `profile-not-imported` (Task 9's code, reused rather than given a
scope-flavoured synonym), `content-hash-mismatch`, `profile-invalid`, `workspace-path-escape`,
`workspace-not-found`, ... -- converted from the `WorkbenchError` they raise into a failed `Result`
at this module's own boundary, because that is where the public application-service contract begins.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Union

from tools.assessment import scope_resolver
from tools.assessment.workbench import intake_service, workspace
from tools.assessment.workbench.errors import Result, WorkbenchError

#: The keys `scope_resolver.resolve_scope` returns, in its own order and under its own names --
#: declared here so a consumer (and `test_scope_service.py`) can name the contract without
#: re-deriving it, and so any future rename shows up as a failing equality rather than as a quietly
#: forked vocabulary. This module never adds to, removes from or renames this set.
SCOPE_KEYS = (
    "layers_in_scope",
    "per_layer_operations",
    "applicable_criteria",
    "applicable_gates",
)


def get_scope_view(root: Union[str, Path]) -> Result:
    """Resolve and return the assessment scope of the profile `root`'s workspace tracks.

    **A pure read.** Takes no lock, writes nothing, and recomputes the scope on every call from the
    profile currently on record -- replacing that profile with `import_profile` changes what the
    next call reports, with no cache to invalidate.

    `data` is a plain JSON tree: `profile_id`, plus `scope` carrying
    `scope_resolver.resolve_scope`'s output **unmodified**, under its own four key names
    (:data:`SCOPE_KEYS`).

    Every failure is an issue, never an exception: `profile-not-imported` for a workspace whose
    profile has not been imported yet (an ordinary lifecycle state the CLI and M2Db's protocol
    render, not an exceptional one), plus whatever `intake_service.load_profile` and
    `workspace._load_layout` diagnose -- `content-hash-mismatch`, `profile-invalid`,
    `workspace-path-escape`, `workspace-not-found`, ...
    """
    try:
        layout = workspace._load_layout(root)
        profile = intake_service.load_profile(layout)
    except WorkbenchError as exc:
        return exc.as_result()

    # The frozen M2a resolver, called on a profile the shared reader has already schema-validated.
    # Its output is returned as it stands: this service adds no key, drops no key and renames none.
    scope: dict[str, Any] = scope_resolver.resolve_scope(profile)

    return Result.success({"profile_id": profile["profile_id"], "scope": scope})
