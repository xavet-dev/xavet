"""The trials, intake records and evidence items that `test_admissibility*.py` share."""

from __future__ import annotations

from tools.assessment.admissibility import (
    EvidenceItem,
    classify_admissibility,
)

SESSION_ID = "ses-0001"
TRIAL_ID = "tri-" + "b" * 32
OTHER_TRIAL_ID = "tri-" + "c" * 32
BASELINE = "dec-" + "1" * 32
OTHER_BASELINE = "dec-" + "2" * 32
INTAKE_ID = "evi-" + "a" * 32

#: Task 7's fourth binding dimension. `CHECKPOINT_SUPERSEDED` is the id a re-record after a
#: resolution supersedes: evidence collected against it must still match through the chain.
CHECKPOINT_ID = "chk-" + "d" * 32
OTHER_CHECKPOINT_ID = "chk-" + "e" * 32
CHECKPOINT_SUPERSEDED = "chk-" + "f" * 32

#: `_classify`'s way of telling "the checkpoint dimension was not consulted at all" -- the M3A-2a
#: call, which passes no such argument -- from "it was consulted with `None`".
_NOT_ASKED = object()


def _trial(trial_id: str = TRIAL_ID, baseline: str = BASELINE) -> dict:
    """A trial-execution record of the shape `trial-execution-record.schema.json` fixes, cut down to
    the two facts admissibility reads from it: which trial it is, and which configuration baseline
    it was started against."""
    return {
        "trial_id": trial_id,
        "session_id": SESSION_ID,
        "test_case_ref": "TC-003",
        "status": "in-progress",
        "initial_state": {
            "configuration_baseline_declaration": baseline,
            "developer_instructions_declaration": "dec-" + "3" * 32,
            "developer_instructions_ref": "instr-open-load",
        },
        "actions": [],
        "deviations": [],
        "evidence_refs": [],
        "checkpoint_refs": [],
        "performed_by": "par-operator-1",
        "started_at": "2026-08-23T09:00:00Z",
    }


def _intake(
    *,
    intake_id: str = INTAKE_ID,
    kind: str = "exported-artifact",
    source: str = "operator",
    completeness=None,
    trial_ref=TRIAL_ID,
    baseline: str = BASELINE,
    collected_by="par-operator-1",
    session_id: str = SESSION_ID,
    artifact_digest=None,
    checkpoint_ref=None,
    supersedes=None,
) -> dict:
    """A valid `evidence-intake-record` document, in the shape Task 4's schema validates."""
    reference = {
        "id": intake_id,
        "kind": kind,
        "locator": "build/out.arxml",
        "hash": "sha256:" + "cd" * 32,
        "collected_at": "2026-08-23T09:10:00Z",
    }
    if collected_by is not None:
        reference["collected_by"] = collected_by
    binding = {"configuration_baseline_declaration": baseline}
    if trial_ref is not None:
        binding["trial_ref"] = trial_ref
    if artifact_digest is not None:
        binding["artifact_digest"] = artifact_digest
    if checkpoint_ref is not None:
        binding["checkpoint_ref"] = checkpoint_ref
    intake = {
        "intake_id": intake_id,
        "session_id": session_id,
        "reference": reference,
        "object": intake_id,
        "source": source,
        "binding": binding,
        "recorded_by": "kta",
        "recorded_at": "2026-08-23T09:10:00Z",
    }
    if completeness is not None:
        intake["completeness"] = completeness
    if supersedes is not None:
        intake["supersedes"] = supersedes
    return intake


def _classify(
    intake,
    *,
    trial=None,
    integrity_verified=True,
    collector_registered=True,
    checkpoint_ref=_NOT_ASKED,
):
    """`classify_admissibility` with this module's fixtures filled in.

    `checkpoint_ref` defaults to `_NOT_ASKED` rather than to `None` so the helper can tell
    *"the fourth binding dimension was not consulted"* -- M3A-2a's behavior, which passes the
    argument not at all -- from *"it was consulted with an empty set"*, which are different
    questions with different answers (Task 7).
    """
    if trial is None:
        trial = _trial()
    if checkpoint_ref is _NOT_ASKED:
        return classify_admissibility(
            intake,
            trial=trial,
            session_id=SESSION_ID,
            integrity_verified=integrity_verified,
            collector_registered=collector_registered,
        )
    return classify_admissibility(
        intake,
        trial=trial,
        session_id=SESSION_ID,
        integrity_verified=integrity_verified,
        collector_registered=collector_registered,
        checkpoint_ref=checkpoint_ref,
    )


DIGEST_ONE = "sha256:" + "11" * 32
DIGEST_TWO = "sha256:" + "22" * 32
DIGEST_THREE = "sha256:" + "33" * 32
ITEM_A = "evi-" + "a" * 32
ITEM_B = "evi-" + "b" * 32
ITEM_C = "evi-" + "c" * 32

#: `_item`'s way of telling "no trial was passed" from "the trial could not be resolved", which are
#: different inputs with different reasons (`unbound-to-trial` versus `trial-unresolved`).
_TRIAL_OF_RECORD = object()


def _item(
    intake_id: str = ITEM_A,
    *,
    trial=_TRIAL_OF_RECORD,
    integrity_verified: bool = True,
    collector_registered: bool = True,
    against_checkpoint=_NOT_ASKED,
    **intake_kwargs,
) -> EvidenceItem:
    """One entry of `precedence`'s input: an intake document, the id the service tracks it under,
    and the `Admissibility` the service already derived for it.

    `precedence` takes the derived verdict rather than re-deriving it for the reason
    `classify_admissibility` takes `integrity_verified` and `collector_registered` rather than
    computing them -- the facts they rest on need the stored bytes and the frozen register, and this
    module has neither.

    `against_checkpoint` is the *classify-side* argument of Task 7's fourth binding dimension and is
    named apart from the `checkpoint_ref` an intake **document** carries, which reaches `_intake`
    through `intake_kwargs`: the two are the question and the answer and a test that spelled them
    the same could not state a mismatch."""
    intake = _intake(intake_id=intake_id, **intake_kwargs)
    resolved = _trial() if trial is _TRIAL_OF_RECORD else trial
    # `_classify` is deliberately not reused: it fills a missing trial in, and `trial=None` -- "the
    # trial could not be resolved" -- is one of this helper's own inputs.
    dimension = {} if against_checkpoint is _NOT_ASKED else {"checkpoint_ref": against_checkpoint}
    return EvidenceItem(
        intake_id=intake_id,
        intake=intake,
        admissibility=classify_admissibility(
            intake,
            trial=resolved,
            session_id=SESSION_ID,
            integrity_verified=integrity_verified,
            collector_registered=collector_registered,
            **dimension,
        ),
    )


def _independent_artifact(intake_id: str = ITEM_A, *, digest: str = DIGEST_ONE) -> EvidenceItem:
    """The `artifact-correctness` row's governing shape: an independently checked artifact, bound to
    the trial and to the digest of the artifact the claim is about."""
    return _item(
        intake_id,
        source="independent-tool",
        kind="report",
        artifact_digest=digest,
    )


def _sut_report(intake_id: str = ITEM_B, *, digest=DIGEST_ONE) -> EvidenceItem:
    """The corroborating-only shape of both the first two rows: a generated report from the system
    under test."""
    return _item(intake_id, source="sut", kind="report", artifact_digest=digest)
