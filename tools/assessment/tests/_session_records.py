"""Sessions to record in, and what a refused record must leave alone, shared by the tests of the
session services: participants, declarations, diagnostics, trials, checkpoints, input checkpoints,
conflict resolutions and gate determinations.
"""

from __future__ import annotations

from pathlib import Path

from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import session_service, storage

ACTOR = "assessor-1"
INSTRUCTIONS_REF = "docs/dev/create-arxml.md"

#: A registered participant who is *not* an operator, and deliberately a `reviewer` rather than a
#: role-less entry, so a refusal is about the role required and not about a malformed register. For
#: trials, checkpoints and input checkpoints it is the role policy's refusal branch. A resolution's
#: `resolved_by` is held to no role, and this participant proves it. A gate determination is a
#: judgement over recorded facts rather than an operator act, and nothing in the repository states a
#: role for it -- so this participant must be able to perform one, which is what proves the role
#: policy stayed at the three rules `resolve_attribution` states.
REVIEWER = {
    "id": "rev-1",
    "name": "Robin Reviewer",
    "organization": "Independent Assessors Ltd",
    "roles": ["reviewer"],
    "declared_independence": {
        "organizationally_independent_of_sut_vendor": True,
        "relationship_to_sut": "no commercial or employment relationship with the SUT vendor",
    },
}


def _session(tmp_path: Path) -> Path:
    """A session as `session init` leaves it, bound to a freshly published bundle."""
    source = _workbench_fixtures.make_bare_workspace(tmp_path, actor=ACTOR, status="frozen")
    _workbench_fixtures.publish_frozen_bundle(source)
    result = session_service.init_session(tmp_path / "session", from_frozen=source, actor=ACTOR)
    assert result.ok, result.to_json()
    return tmp_path / "session"


def _open_session(tmp_path: Path, **overrides) -> Path:
    """An open session whose register holds the default operator and `REVIEWER`."""
    kwargs = {
        "actor": ACTOR,
        "instruction_refs": (INSTRUCTIONS_REF,),
        "participants": (_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT, REVIEWER),
    }
    kwargs.update(overrides)
    return _workbench_fixtures.make_open_session(tmp_path, **kwargs)


def _protocol_snapshot(root: Path) -> tuple:
    """What a refused commit must not have moved: the manifest and the audit trail.

    Not the store: the commit precondition is checked *after* the content-addressed object is
    published, so a refusal there leaves an orphan nothing names -- the protocol's own
    orphan-rather-than-delete rule, not a partial commit.
    """
    return (
        _workbench_fixtures.read_session_manifest(root),
        _workbench_fixtures.read_audit_log_lines(root),
    )


def _track(root: Path, category: str, name: str, document) -> None:
    """Write `document` into `category` and track it, past every service.

    The one hand-built route its callers take, and only where no verb gives them the record:

    - states no supported command sequence produces: *another session's* record where this session
      tracks it, which is what the reader's session check exists for, a record filed in a slot its own
      id does not name, one that is not schema-valid or not the only one of its kind, and a reference
      that resolves to nothing -- a *valid* record saying something this session cannot support,
      which is what separates a dangling reference from a tampered file;
    - for the checkpoint tests, the two records no verb minted when they were written: an evidence
      *resolution* (Task 10) and an intake carrying `binding.checkpoint_ref` (Task 12).

    Written through the store, so the reader under test still re-hashes what it reads.
    """
    path = storage.write_content_addressed_object(Path(root) / category, name, document)
    manifest = _workbench_fixtures.read_session_manifest(root)
    manifest["objects"][name] = str(path.relative_to(Path(root)))
    _workbench_fixtures.write_session_manifest(root, manifest)
