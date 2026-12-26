"""The edge of one comparison.

Everything else in this package is a function of already-loaded values: `expected.py` takes a join
configuration and a manifest, `diff.py` takes two projections and a map, `consistency.py` takes one
projection, `oracle.py` takes five inputs and a policy. None of them opens a file it was not handed,
and none of them knows what time it is. This module is where that stops being true exactly once: it
reads the five documents `xavet arxml compare` is pointed at, runs the core over them, stamps the
findings, and returns the one artifact of the comparison that crosses a boundary.

It sits here rather than in `workbench/cli/arxml_compare_commands.py` for the reason `validate`
calls `schema_validation.validate_documents` and `read` calls `candidate.read_projection`: a command
surface names a document, picks a shape and prints what came back. It does not hold a pipeline. The
verb is thirty lines that map a named refusal onto an issue code and an exit code, which is exactly
what the two verbs beside it are.

**Four things this module decides, and each is the plan's own decision made executable.**

1. **A missing or digest-mismatched validation record is a refusal; `invalid` and `blocked` are
   findings.** M3B-1b left one gap open -- `read` establishes nothing about a document's validity,
   and the composition requirement was stated in six documents and enforced by no code. Requiring a
   digest-matched record turns operator discipline into a data dependency a test can check. What is
   refused is a comparison whose *provenance* is unknown: no record, a record that is not a record,
   a record naming no such document, a record whose `document_digest` is `null` (the schema permits
   it for a document that could not be opened, and identity cannot be established from it), or one
   whose digest is not these bytes. A record reporting `invalid` or `blocked` is the opposite case
   and the comparison proceeds: `blocked` is a produced outcome that is never a silent
   skip, the licensed XSD is gitignored and the default install has no validator, so `blocked` is
   the **ordinary CI path** and refusing it would make this milestone's own fixtures unrunnable.

2. **The candidate is located inside the record by the key's own stated base.**
   `arxml-schema-validation-record`'s `$defs.document_key` says "relative to the directory the
   record's keys are stated against", which is the record's own directory -- not the repository root
   unconditionally, and not the `--candidate` argument as it was typed. A SUT export sitting outside
   this repository has no repository-relative key at all, and that is the ordinary case rather than
   an edge one.

3. **Determinism is the point of stamping at the edge.** `finding.schema.json` requires `id` and
   `detected_at`; a clock taken inside the comparison would make one comparison produce different
   bytes on every run, destroying the property `xavet arxml read` already holds and a re-run of an
   assessment needs. So the core returns unattributed `FindingDraft`s, :func:`stamp` attaches the
   attribution here, `detected_at` comes from an injected clock (a parameter, defaulting to
   :func:`utc_now_iso`), and `id` is a **digest of the finding's own content** -- not a counter and
   not a random value, so two runs over the same inputs with the same clock produce byte-identical
   output and an id changes when the finding's content changes and only then.
   `applicability.to_finding` is reused verbatim; `applicability.finding_draft_key` is deliberately
   **not**: it indexes `source_refs` for an `applicability-rule` ref kind and
   `affected_scope[0]["operation"]`, and a comparison finding carries neither, so calling it on this
   shape raises.

4. **A digest describes the bytes that were read, not a second reading of the same path.** Each of
   the four YAML inputs is read once, as bytes, and the digest in `inputs` is taken over exactly
   those bytes -- which is why the `build_*` entry points are used here rather than the `read_*`
   wrappers beside them. A digest taken by re-opening a file describes whatever that file held the
   second time. The candidate is the one input that *is* opened twice, because the reader takes a
   path rather than bytes: it is hashed by `loading.document_digest` for the provenance check and
   read by `arxml/candidate.py` afterwards, and the two digests are compared, so a document swapped
   between them is refused rather than attested. Two inputs are digested by nobody and are named
   here rather than left to be discovered: the **join configuration** beside the contract and the
   **reference's own architecture documents**, both of which materially determine the expected side.
   `inputs` is `required` with `unevaluatedProperties: false` over five keys, so naming them would
   be a change to a committed schema; the schema's own wording says which five it carries.

**What is reference-neutral here and what is not.** :data:`CAPABILITY_ID` is the oracle capability
this comparator *implements* -- `reference-project-contract.schema.json` lets any contract declare
it, and the EPB contract does. :data:`JOIN_FILE_NAME` names a *kind* of document, the way
`record.RECORD_FILE_NAME` names a kind of record. Neither is knowledge about EPB: the manifest's
collection tokens, the tag naming each reference document and the coverage exceptions all arrive as
data from the join configuration beside the contract, and Task 9's source scan of this package stays
clean because of it.
"""

from __future__ import annotations

import dataclasses
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Optional, Sequence, Union, cast

from tools.assessment import _filesystem, applicability
from tools.assessment import schema as assessment_schema
from tools.assessment._canonical_json import canonical_json_digest
from tools.assessment.arxml import candidate as candidate_module
from tools.assessment.arxml import canonical as canonical_module
from tools.assessment.arxml import loading as loading_module
from tools.assessment.arxml import record as record_module
from tools.assessment.compare import consistency as consistency_module
from tools.assessment.compare import diff as diff_module
from tools.assessment.compare import expected as expected_module
from tools.assessment.compare import identity as identity_module
from tools.assessment.compare import oracle as oracle_module
from tools.assessment.compare import reading

#: The declared oracle capability this comparator implements. Not invented here: it is
#: `oracle_capabilities[].capability_id` in the reference project contract, and this milestone
#: implements the one the EPB contract already declares rather than minting a second name for the
#: same comparison. Every input that binds itself to a capability -- the join configuration, the
#: identity map, the policy -- is checked against this one value, so a map authored for a
#: symbol-table comparison cannot be handed to an architecture-graph one.
CAPABILITY_ID = "architecture-graph-diff"

#: The join configuration's own file name, looked for beside the contract. A *kind* of document
#: rather than a path anyone typed, exactly as `record.RECORD_FILE_NAME` is: what it contains is
#: reference-specific, where it lives is a convention this project keeps.
JOIN_FILE_NAME = "architecture-join.yaml"

#: The committed schema one comparison's result validates against, and the version this module
#: writes. The version is a property of the schema rather than a term an assessor reads, which is
#: why it is a `const` there and a constant here rather than a catalog entry.
RESULT_SCHEMA_NAME = "architecture-comparison-result"
RESULT_SCHEMA_VERSION = "1"

#: The per-test policy input's own version. That document carries **no** committed JSON Schema, for
#: the reason `architecture-join.yaml` carries none (Task 3's deviation 2): every committed schema
#: in this tree describes an artifact that crosses a boundary between tools, and this one is read by
#: one function in one repository. :func:`build_policy` refuses a malformed one by name instead,
#: against the same closed-reason-set pattern `identity.py` and `expected.py` use.
POLICY_SCHEMA_VERSION = "1"

#: What a comparison finding's `detected_by` says. The declared capability that produced it, rather
#: than an operator name or a machine name: `compare` takes no `--actor`, touches no session, and
#: `detected_by` travels into evidence bundles. It is also the last field that could have made two
#: otherwise identical runs differ, which is why it is a constant and not an input.
DETECTED_BY = CAPABILITY_ID


# --------------------------------------------------------------------------
# Refusals.
# --------------------------------------------------------------------------

#: The provenance of the compared bytes could not be established. One reason each, because they send
#: an operator to five different places, but one *issue code* at the command line for the reason
#: `arxml-validation-blocked` has one for four blocked reasons: the consequence is identical, and it
#: is that nothing may be concluded from this comparison at all.
REASON_RECORD_UNUSABLE = "record-unusable"
REASON_CANDIDATE_UNLOCATABLE = "candidate-unlocatable"
REASON_CANDIDATE_NOT_RECORDED = "candidate-not-recorded"
REASON_CANDIDATE_DIGEST_UNKNOWN = "candidate-digest-unknown"
REASON_CANDIDATE_DIGEST_MISMATCH = "candidate-digest-mismatch"

#: An input that is not the document it claims to be.
REASON_CONTRACT_UNREADABLE = "contract-unreadable"
REASON_CONTRACT_NOT_YAML = "contract-not-yaml"
REASON_CONTRACT_INVALID = "contract-invalid"
REASON_CAPABILITY_NOT_DECLARED = "capability-not-declared"
REASON_MANIFEST_UNREADABLE = "manifest-unreadable"
REASON_MANIFEST_NOT_YAML = "manifest-not-yaml"
REASON_MANIFEST_STALE = "manifest-stale"
REASON_MAP_UNREADABLE = identity_module.REASON_MAP_UNREADABLE
REASON_MAP_NOT_YAML = identity_module.REASON_MAP_NOT_YAML
#: One condition, one word, three documents: the map, the join and the policy each declare a
#: capability and each is refused by this reason where it names another one. Aliased rather than
#: respelled, so the three cannot come to disagree about what the refusal is called.
REASON_CAPABILITY_MISMATCH = identity_module.REASON_CAPABILITY_MISMATCH
REASON_POLICY_UNREADABLE = "policy-unreadable"
REASON_POLICY_NOT_YAML = "policy-not-yaml"
REASON_POLICY_MALFORMED = "policy-malformed"
REASON_UNKNOWN_TEST_CASE = "unknown-test-case"

#: The contract selects a fact the join cannot reach in the reference's own documents, and the join
#: does not declare it as a coverage exception. A refusal rather than a finding, and the asymmetry
#: with `unmapped-canonical-id` is deliberate: that condition is about the *identity map*, which
#: `identity.py` says "can arrive from the party being assessed", so it is a statement the assessor
#: must be told about a comparison that still ran. This one is about the reference and the join
#: beside it -- this project's own contract-side bookkeeping -- and it means the comparison silently
#: covers less than the contract selected. `coverage_exceptions` exists precisely so that a
#: shortfall is *declared*; an undeclared one is refused for the reason a stale manifest is.
REASON_COVERAGE_SHORTFALL = "coverage-shortfall"

#: The identity map or the join configuration was authored against a different frozen reference than
#: the contract names. Both documents carry `reference_id`/`reference_version` and the map schema
#: says they "bind an instance to one contract and one declared capability" -- only the capability
#: half was enforced, so a map from an earlier frozen version, where most `canonical_id`s still
#: match, was accepted and compared against silently.
REASON_REFERENCE_MISMATCH = "reference-mismatch"

#: The join selects manifest facts of a kind the contract's declared capability does not say it
#: compares. The contract's `oracle_capabilities[].compares_fact_kinds` is the only statement
#: anywhere of *what* this capability compares, and until this reason existed it was read by
#: nothing: `_check_contract` checked that the capability was declared, `_check_reference` checked
#: the reference id and version, `expected.read_join_configuration` accepts any non-empty string as
#: a `fact_kind`, and `expected.architecture_facts` selects manifest facts solely by that string. A
#: stale or mistyped `architecture-join.yaml` could therefore narrow the expected projection -- or
#: empty it, which reads as a candidate with nothing missing -- while passing every check the
#: comparator made. Refused rather than reported, for the reason `coverage-shortfall` is: it is a
#: defect in this project's own contract-side bookkeeping, and it means the comparison silently
#: covers something other than what the contract asked for.
REASON_FACT_KIND_NOT_COMPARED = "fact-kind-not-compared"

#: This project's own code produced a result its own committed schema rejects. Not an operator
#: condition and not an input problem -- it is a defect here -- but it is refused by name rather than
#: printed, for the reason `record.build_record` validates what it built: a caller must never be
#: handed an artifact that looks like an assessment and is not one.
REASON_RESULT_INVALID = "result-invalid"

#: Exactly the reasons that mean "the provenance of these bytes is unknown". The command surface maps
#: this set to its own issue code and everything else to the other one, so a refusal's *code* is
#: derived from one declared set rather than from a chain of comparisons free to miss a member.
PROVENANCE_REASONS = frozenset(
    (
        REASON_RECORD_UNUSABLE,
        REASON_CANDIDATE_UNLOCATABLE,
        REASON_CANDIDATE_NOT_RECORDED,
        REASON_CANDIDATE_DIGEST_UNKNOWN,
        REASON_CANDIDATE_DIGEST_MISMATCH,
    )
)

#: Every reason a comparison may refuse for. The two loaders this module composes close their own
#: vocabularies already, so theirs are **unioned in** rather than restated: a reason `identity.py`
#: adds later is a reason this module can carry without a second edit, and a reason that exists in
#: neither place cannot be raised at all.
COMPARISON_REFUSAL_REASONS = (
    frozenset(
        (
            REASON_RECORD_UNUSABLE,
            REASON_CANDIDATE_UNLOCATABLE,
            REASON_CANDIDATE_NOT_RECORDED,
            REASON_CANDIDATE_DIGEST_UNKNOWN,
            REASON_CANDIDATE_DIGEST_MISMATCH,
            REASON_CONTRACT_UNREADABLE,
            REASON_CONTRACT_NOT_YAML,
            REASON_CONTRACT_INVALID,
            REASON_CAPABILITY_NOT_DECLARED,
            REASON_MANIFEST_UNREADABLE,
            REASON_MANIFEST_NOT_YAML,
            REASON_MANIFEST_STALE,
            REASON_POLICY_UNREADABLE,
            REASON_POLICY_NOT_YAML,
            REASON_POLICY_MALFORMED,
            REASON_UNKNOWN_TEST_CASE,
            REASON_COVERAGE_SHORTFALL,
            REASON_REFERENCE_MISMATCH,
            REASON_FACT_KIND_NOT_COMPARED,
            REASON_RESULT_INVALID,
        )
    )
    | identity_module.IDENTITY_MAP_REFUSAL_REASONS
    | expected_module.EXPECTED_PROJECTION_REFUSAL_REASONS
)


class ComparisonError(Exception):
    """A named, complete refusal to compare, carrying one reason from
    :data:`COMPARISON_REFUSAL_REASONS`.

    The same shape `IdentityMapError` and `ExpectedProjectionError` have, and it is the *only*
    exception the command surface has to know about beside the loader's own: the two composed
    loaders' refusals are re-raised as this class, with their reason and their sentence carried
    through unchanged, so a caller maps one hierarchy onto one exit code rather than three onto
    three.
    """

    REFUSAL_REASONS = COMPARISON_REFUSAL_REASONS

    def __init__(self, reason: str, detail: str) -> None:
        if reason not in self.REFUSAL_REASONS:
            raise ValueError(f"unknown comparison refusal reason: {reason!r}")
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def utc_now_iso() -> str:
    """The current instant as an RFC 3339 UTC timestamp, the form every record in this tree uses.

    The one clock in this milestone, and it is reachable only from here. Every function below takes
    the timestamp as a value, so a test can pin it and two runs under one pinned clock produce
    identical bytes -- which is an exit condition of this plan rather than a nicety.
    """
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


# --------------------------------------------------------------------------
# The per-test policy input.
# --------------------------------------------------------------------------


def known_test_case_ids(document: Mapping[str, Any]) -> set[str]:
    """Every test-case id the policy document declares.

    The code-level counterpart of `catalog_loader.known_criterion_ids`, and it exists for the same
    reason: `finding.schema.json` validates a `source_refs[].ref` as a non-empty string, so
    *existence* is a check code has to make or nobody makes. A comparison touches no workspace and
    no session, so the set of test cases it can honestly cite is the set the policy input itself
    declares -- and a `test_case_id` outside it is a citation in form only.
    """
    declared = document.get("test_cases")
    return set(declared) if isinstance(declared, Mapping) else set()


def build_policy(document: Any, *, capability_id: str) -> oracle_module.ComparisonPolicy:
    """`document` as the policy one comparison runs under, or a named refusal.

    Checked in the order the checks depend on each other, exactly as `identity.build_identity_map`
    is: a document with no `capability_id` has not been authored "for the wrong capability", and
    saying so would send an operator looking for a value that is not there.

    The document declares its test cases and then names which of them this run *is*. A single flat
    `{test_case_id, unexpected_entity_policy}` pair would have been smaller and would have made the
    existence check unwritable -- there would be nothing for the id to be checked against, and a
    typo would travel into every finding's `source_refs` as a citation of nothing.
    """
    if not isinstance(document, Mapping):
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            f"a comparison policy is a mapping, and this document is a {type(document).__name__}",
        )
    version = document.get("schema_version")
    if version != POLICY_SCHEMA_VERSION:
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            f"the policy declares schema_version {version!r}, and this comparator writes and reads "
            f"{POLICY_SCHEMA_VERSION!r}",
        )
    declared_capability = document.get("capability_id")
    if declared_capability != capability_id:
        raise ComparisonError(
            REASON_CAPABILITY_MISMATCH,
            f"the policy is authored for capability {declared_capability!r}, and the comparison "
            f"being run is {capability_id!r}",
        )
    test_case_id = document.get("test_case_id")
    if not isinstance(test_case_id, str) or not test_case_id:
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            "a comparison policy names the test case its findings cite, as a non-empty "
            "`test_case_id`",
        )
    if not isinstance(document.get("test_cases"), Mapping):
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            "a comparison policy declares its test cases as a `test_cases` mapping keyed by id",
        )
    if test_case_id not in known_test_case_ids(document):
        # One id, checked directly. `catalog_loader.unknown_criterion_refs`' plural shape is right
        # where a document cites many refs; a policy names exactly one test case, and a plural
        # helper called with a one-element list and immediately indexed `[0]` is that shape
        # borrowed rather than needed.
        raise ComparisonError(
            REASON_UNKNOWN_TEST_CASE,
            f"the policy runs as test case {test_case_id!r} and declares no such test case, so every "
            "finding's source_ref would cite nothing: it declares "
            + (", ".join(sorted(repr(known) for known in known_test_case_ids(document))) or "none"),
        )
    entry = document["test_cases"][test_case_id]
    if not isinstance(entry, Mapping):
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            f"the declared test case {test_case_id!r} is a {type(entry).__name__} rather than a "
            "mapping",
        )
    allow_list = entry.get("allow_list") or ()
    if not isinstance(allow_list, (list, tuple)) or not all(
        isinstance(member, str) for member in allow_list
    ):
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            f"the declared test case {test_case_id!r} carries an allow_list that is not a list of "
            "candidate keys",
        )
    entity_policy = entry.get("unexpected_entity_policy", oracle_module.POLICY_FORBID)
    if not isinstance(entity_policy, str):
        raise ComparisonError(
            REASON_POLICY_MALFORMED,
            f"the declared test case {test_case_id!r} carries an unexpected_entity_policy that is "
            f"not a name: {entity_policy!r}",
        )
    try:
        return oracle_module.ComparisonPolicy(
            test_case_id=test_case_id,
            unexpected_entity_policy=entity_policy,
            allow_list=tuple(allow_list),
        )
    except ValueError as exc:
        # The oracle owns that vocabulary and closes it; restating the three members here would be a
        # second copy free to drift from the catalog the first one is checked against.
        raise ComparisonError(REASON_POLICY_MALFORMED, str(exc)) from exc


# --------------------------------------------------------------------------
# Provenance: locating and verifying the candidate inside the record.
# --------------------------------------------------------------------------


def candidate_document_key(candidate_path: Union[str, Path], record_path: Union[str, Path]) -> str:
    """Where `candidate_path` is filed inside the record at `record_path`.

    By the key's own stated base -- `$defs.document_key` says the keys are stated against "the
    directory the record's keys are stated against", which is the directory the record itself lives
    in. Not the repository root unconditionally, and not the `--candidate` argument as typed: a SUT
    export outside this repository has no repository-relative key at all, and that is the ordinary
    case rather than an edge one.

    `record.document_key` is reused rather than reimplemented, so a key here and a key the validator
    wrote resolve identically -- including for a relative invocation and a symlinked directory,
    which that function resolves both sides of.

    The argument is made absolute **against the process's own directory** before it is handed over,
    and that is the whole of what makes the rule above true. `record.document_key` reads a relative
    path as relative to the base it is given, which is right for its own caller (`validate` passes
    the current directory as the base, so the two agree) and wrong here: this base is the record's
    directory, so `--candidate export/known-good.arxml` would be keyed as `export/known-good.arxml`
    -- the argument as typed, which is exactly what this function exists not to do. A valid bundle
    was then refused as unrecorded depending only on how the operator spelled the path.
    """
    source = Path(candidate_path).expanduser()
    if not source.is_absolute():
        source = Path.cwd() / source
    try:
        return record_module.document_key(source, Path(record_path).parent)
    except record_module.RecordError as exc:
        raise ComparisonError(REASON_CANDIDATE_UNLOCATABLE, str(exc)) from None


def validation_outcome(
    record: Mapping[str, Any], *, document_key: str, document_digest: str
) -> oracle_module.ValidationOutcome:
    """What the record says about the document at `document_key`, refusing where it says nothing.

    Three refusals and one answer. A record that names no such document establishes nothing about
    these bytes; a `document_digest` of `null` -- which the schema permits for a document that could
    not be opened at all -- cannot establish identity either, and a `document-unreadable` record
    contradicts the successful read that got us here in any case; and a digest that is not this
    document's is a record about *some other* bytes. Each of the three would otherwise produce an
    artifact that looks like an assessment of this document and is not.

    Everything else -- `valid`, `invalid`, `blocked` with any of its four reasons -- is an answer the
    oracle turns into a finding or into silence. `blocked` in particular is the ordinary path: the
    licensed schema is gitignored and CI has no validator.
    """
    documents = record.get("documents") or {}
    entry = documents.get(document_key)
    if not isinstance(entry, Mapping):
        raise ComparisonError(
            REASON_CANDIDATE_NOT_RECORDED,
            f"the schema-validation record names no document at {document_key!r}, so nothing is "
            "established about the bytes being compared",
        )
    recorded = entry.get("document_digest")
    if recorded is None:
        raise ComparisonError(
            REASON_CANDIDATE_DIGEST_UNKNOWN,
            f"the record files {document_key!r} with no document digest, so the bytes it describes "
            "cannot be shown to be the bytes being compared",
        )
    if recorded != document_digest:
        raise ComparisonError(
            REASON_CANDIDATE_DIGEST_MISMATCH,
            f"the record describes other bytes at {document_key!r}: it carries digest "
            f"{recorded!r} and the document being compared hashes to {document_digest!r}",
        )
    return oracle_module.ValidationOutcome.from_record_entry(document_key, entry)


# --------------------------------------------------------------------------
# Stamping: attribution, and an id that is a function of content.
# --------------------------------------------------------------------------


def finding_id(kinded: oracle_module.KindedFindingDraft) -> str:
    """A stable, content-derived id for one kinded draft.

    A readable prefix -- the kind -- and the full, untruncated canonical-JSON digest of the kind and
    every field of the draft. Collision-resistant at full SHA-256 strength, never "collision-free":
    no finite-length digest is provably free of collisions, and describing it that way would be
    false.

    This is the comparator's **own** function rather than `applicability.finding_draft_key`. That
    helper indexes `source_refs` for an `applicability-rule` ref kind and
    `affected_scope[0]["operation"]`; a comparison finding cites `test-case` and carries no
    `operation`, so calling it on this shape raises `StopIteration` and then `KeyError`.
    Generalising it would touch `assessment_package_builder.py`, which keys `finding_attribution` on
    it, and a test pinning its literal call string.

    The kind is part of the digested content, not merely of the prefix: two kinds are two conditions
    even where every other field agreed, and an id that ignored the kind would let one of them
    silently replace the other in any map keyed on it.
    """
    payload = {"kind": kinded.kind, **dataclasses.asdict(kinded.draft)}
    return f"{kinded.kind}--{canonical_json_digest(payload)}"


def stamp(
    drafts: Sequence[oracle_module.KindedFindingDraft],
    *,
    detected_at: str,
    detected_by: str = DETECTED_BY,
) -> tuple[dict[str, Any], ...]:
    """Every draft as a `{kind, finding}` result entry, attributed.

    `applicability.to_finding` does the attaching -- verified to copy a draft's fields verbatim and
    to impose no shape of its own, which is why it is reused rather than reimplemented beside a
    second idea of what a finding looks like. One `detected_at` for the whole call, passed in: a
    clock read per draft would make one comparison's findings disagree about when the comparison
    happened.
    """
    return tuple(
        {
            "kind": kinded.kind,
            "finding": applicability.to_finding(
                kinded.draft,
                finding_id=finding_id(kinded),
                detected_by=detected_by,
                detected_at=detected_at,
            ),
        }
        for kinded in drafts
    )


# --------------------------------------------------------------------------
# The run.
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ComparisonRun:
    """One comparison's result document, with the two facts a caller reports beside it.

    `document_key` is where the candidate was filed inside the validation record, which is the only
    name for the compared document this run may print: the path the operator typed names the machine
    the comparison ran on, and every refusal in this package is written to keep that out of console
    output.
    """

    result: Mapping[str, Any]
    document_key: str

    @property
    def results(self) -> tuple[Mapping[str, Any], ...]:
        """Every `{kind, finding}` entry, in the order the oracle emitted them."""
        return tuple(self.result["results"])

    @property
    def kinds(self) -> tuple[str, ...]:
        """Which kinds this comparison produced, in `oracle.FINDING_KINDS` order.

        Answered by `oracle.kinds_in_order` rather than by a set comprehension here: the oracle
        already owns that question for its own drafts, and a second spelling of it in production is
        one of the two the helper's own docstring warns can come to disagree.
        """
        return oracle_module.kinds_in_order(entry["kind"] for entry in self.results)

    @property
    def summary(self) -> str:
        """One line counting what was produced, per kind, in emission order."""
        counts = {
            kind: sum(1 for entry in self.results if entry["kind"] == kind) for kind in self.kinds
        }
        detail = ", ".join(f"{count} {kind}" for kind, count in counts.items())
        return f"{len(self.results)} result(s)" + (f": {detail}" if detail else "")


def compare_documents(
    *,
    candidate: Union[str, Path],
    contract: Union[str, Path],
    identity_map: Union[str, Path],
    validation_record: Union[str, Path],
    policy: Union[str, Path],
    detected_at: Optional[str] = None,
) -> ComparisonRun:
    """Compare one candidate document against what `contract` selects, and return the result.

    The order of the steps is not incidental. The four small inputs are read and checked **before**
    anything large is parsed, so an operator who named the wrong policy file learns it without
    waiting for two reference documents to be read; the provenance check comes before the comparison
    for the stronger reason that a comparison whose inputs are unproven must not be performed at all
    rather than performed and discarded.

    Raises :class:`ComparisonError` for every named refusal and `loading.LoadError` for a candidate
    document the hardened loader refuses -- the same hierarchy `xavet arxml read` maps, so a hostile
    document is refused here by exactly the name it is refused by there.
    """
    policy_bytes, policy_document = _read_document(
        policy, unreadable=REASON_POLICY_UNREADABLE, not_yaml=REASON_POLICY_NOT_YAML, label="policy"
    )
    comparison_policy = build_policy(policy_document, capability_id=CAPABILITY_ID)

    contract_bytes, contract_document = _read_document(
        contract,
        unreadable=REASON_CONTRACT_UNREADABLE,
        not_yaml=REASON_CONTRACT_NOT_YAML,
        label="reference project contract",
    )
    _check_contract(contract_document)
    # Resolved **once**, and every path derived from that one value. The reference root and the
    # join beside the contract used to be derived from two different spellings of the same
    # argument -- one resolved, one not -- so a symlinked `--contract` took the manifest and the
    # reference ARXML from the resolved reference tree and the join configuration from the
    # symlink's own directory. That is two references in one comparison, and the join is precisely
    # the document that says which facts are selected and which are excepted from coverage.
    try:
        contract_path = _filesystem.resolve(contract)
    except (OSError, ValueError):
        # The contract was read, so this is a link that the kernel follows and nobody can read. The
        # error's text holds the absolute path.
        raise ComparisonError(
            REASON_CONTRACT_UNREADABLE, "the contract's path could not be resolved"
        ) from None
    reference_root = contract_path.parent.parent
    manifest = _read_manifest(contract_document, reference_root=reference_root)
    try:
        join = expected_module.read_join_configuration(
            contract_path.parent / JOIN_FILE_NAME, capability_id=CAPABILITY_ID
        )
    except expected_module.ExpectedProjectionError as exc:
        # The same three lines the map and the projection get. Without them an absent or malformed
        # join left `ExpectedProjectionError` -- which is not a `ComparisonError` -- to reach the
        # CLI's exit-3 backstop and print a traceback naming the operator's absolute paths, which is
        # the one thing every refusal message in this package is written to prevent.
        raise ComparisonError(exc.reason, exc.detail) from exc
    _check_reference(contract_document, join, label="architecture-join configuration")
    _check_fact_kind(contract_document, join)

    map_bytes, map_document = _read_document(
        identity_map,
        unreadable=REASON_MAP_UNREADABLE,
        not_yaml=REASON_MAP_NOT_YAML,
        label="identity map",
    )
    try:
        map_value = identity_module.build_identity_map(map_document, capability_id=CAPABILITY_ID)
    except identity_module.IdentityMapError as exc:
        raise ComparisonError(exc.reason, exc.detail) from exc
    _check_reference(contract_document, map_value, label="identity map")

    record_bytes, record_document = _read_document(
        validation_record,
        unreadable=REASON_RECORD_UNUSABLE,
        not_yaml=REASON_RECORD_UNUSABLE,
        label="schema-validation record",
    )
    _check_record(record_document)
    document_key = candidate_document_key(candidate, validation_record)
    candidate_digest = loading_module.document_digest(candidate)
    outcome = validation_outcome(
        record_document, document_key=document_key, document_digest=candidate_digest
    )

    candidate_graph = candidate_module.read_candidate(candidate)
    read_digest = candidate_graph["source"]["content_hash"]
    if read_digest != candidate_digest:
        # The document changed between the digest the provenance check was made against and the
        # bytes the reader consumed. Refusing closes the one window in which `inputs.candidate`
        # could attest bytes that were not the bytes compared -- the candidate is the only one of
        # the five inputs that is opened twice, because the reader takes a path rather than bytes.
        raise ComparisonError(
            REASON_CANDIDATE_DIGEST_MISMATCH,
            f"the document at {document_key!r} changed while it was being compared: it hashed to "
            f"{candidate_digest!r} when its provenance was checked and to {read_digest!r} when it "
            "was read",
        )
    candidate_projection = canonical_module.semantic_projection(candidate_graph)
    try:
        expected_projection = expected_module.derive_expected_projection(
            join=join, manifest=manifest, reference_root=reference_root
        )
    except expected_module.ExpectedProjectionError as exc:
        raise ComparisonError(exc.reason, exc.detail) from exc

    unaccounted, _obsolete = expected_module.coverage_shortfall(expected_projection, join)
    if unaccounted:
        # The check existed, was correct, and was called by nothing at runtime -- so a contract fact
        # the join could not reach was simply not compared, and the run reported success. The
        # `obsolete` half stays a test-time concern: an exception that has stopped being true costs
        # no coverage, and refusing on it would make a remediated reference unusable until the list
        # was edited.
        raise ComparisonError(
            REASON_COVERAGE_SHORTFALL,
            "the contract selects facts this reference's own documents do not supply, and the join "
            "declares no coverage exception for them, so a comparison would silently leave them "
            "unassessed: " + ", ".join(repr(canonical_id) for canonical_id in unaccounted),
        )

    difference = diff_module.compute_difference(
        expected=expected_projection,
        candidate=candidate_projection,
        identity_map=map_value,
    )
    consistency = consistency_module.check_candidate(candidate_projection, identity_map=map_value)
    try:
        unmapped = identity_module.unmapped_canonical_ids(map_value, manifest)
    except identity_module.IdentityMapError as exc:
        raise ComparisonError(exc.reason, exc.detail) from exc

    drafts = oracle_module.produce_findings(
        difference=difference,
        consistency=consistency,
        candidate=candidate_projection,
        unmapped_canonical_ids=unmapped,
        validation=outcome,
        policy=comparison_policy,
    )
    result = build_result(
        results=stamp(
            drafts, detected_at=detected_at if detected_at is not None else utc_now_iso()
        ),
        digests={
            "candidate": candidate_digest,
            "contract": _digest(contract_bytes),
            "identity_map": _digest(map_bytes),
            "validation_record": _digest(record_bytes),
            "policy": _digest(policy_bytes),
        },
    )
    return ComparisonRun(result=MappingProxyType(result), document_key=document_key)


def build_result(
    *, results: Sequence[Mapping[str, Any]], digests: Mapping[str, str]
) -> dict[str, Any]:
    """One `architecture-comparison-result` document, validated against its committed schema.

    Validated here rather than only where it is printed, for the reason `record.build_record`
    validates what it built: a caller must never be handed a document that looks like the committed
    artifact and is not one. A failure is this project's own defect and is refused by name, since the
    alternative -- printing it anyway -- puts an invalid artifact into an evidence bundle.
    """
    document = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "inputs": dict(digests),
        "results": [dict(entry) for entry in results],
    }
    validation = assessment_schema.validate_data(
        document, RESULT_SCHEMA_NAME, source_label="<comparison result>"
    )
    if not validation.ok:
        raise ComparisonError(
            REASON_RESULT_INVALID,
            f"the comparison produced a document that is not a valid {RESULT_SCHEMA_NAME}: "
            + "; ".join(str(issue) for issue in validation.issues),
        )
    return document


# --------------------------------------------------------------------------
# Reading, once, with the digest taken over the bytes that were read.
# --------------------------------------------------------------------------


def _read_document(
    path: Union[str, Path], *, unreadable: str, not_yaml: str, label: str
) -> tuple[bytes, Any]:
    """One YAML input as `(bytes, document)`, refused by name.

    The bytes come back because `inputs` digests what was *compared*, not what a second `open()`
    would have found -- a file edited between the two reads would otherwise be described by a digest
    of neither version. A safe loader rather than the default one: three of these five
    inputs can arrive from the party being assessed alongside the export they describe.

    The bounded read, the refusal sentence and the catch tuple are
    :func:`reading.read_yaml_document`'s, shared with the identity map, the join configuration and
    the fact manifest. Three of these five inputs can arrive from the party being assessed, and when
    each reader spelled the sequence itself they drifted on all three of the things a reader can
    drift on -- the byte cap, the `RecursionError` a document nested past the interpreter's limit
    raises, and whether a refusal quotes the `reason` an operator matches on or only its detail.

    This wrapper survives the move because the *label* and the two reasons are per-input here: five
    documents, five pairs of named refusals, one call site.
    """
    return reading.read_yaml_document(
        path, error=ComparisonError, unreadable=unreadable, not_yaml=not_yaml, label=label
    )


def _digest(data: bytes) -> str:
    """A bare lowercase SHA-256 hex digest, the form every digest in this milestone's schemas takes."""
    return hashlib.sha256(data).hexdigest()


def _check_contract(document: Any) -> None:
    """Refuse a contract that is not one, or one that does not declare this capability.

    Against the *committed* schema rather than a shape restated here, exactly as `identity.py`
    checks its map. The capability check is this module's own and is the one that matters at
    runtime: a contract declaring only a symbol-table oracle has no architecture-graph comparison to
    run, and running one anyway would produce findings against a capability nobody claimed.
    """
    validation = assessment_schema.validate_data(
        document, "reference-project-contract", source_label="<reference project contract>"
    )
    if not validation.ok:
        raise ComparisonError(
            REASON_CONTRACT_INVALID,
            "the document is not a valid reference-project-contract: "
            + "; ".join(str(issue) for issue in validation.issues),
        )
    declared = [
        capability.get("capability_id")
        for capability in document.get("oracle_capabilities") or []
        if isinstance(capability, Mapping)
    ]
    if CAPABILITY_ID not in declared:
        raise ComparisonError(
            REASON_CAPABILITY_NOT_DECLARED,
            f"the contract declares no {CAPABILITY_ID!r} oracle capability, so there is no "
            "architecture-graph comparison it asked for: it declares "
            + (", ".join(repr(name) for name in declared) or "none"),
        )


def _check_reference(contract_document: Mapping[str, Any], declared: Any, *, label: str) -> None:
    """Refuse an input authored against a different frozen reference than the contract names.

    The identity map and the join configuration each carry `reference_id` and `reference_version`,
    and the map schema's own description says those fields "bind an instance to one contract and one
    declared capability". Only the capability half was ever enforced, so a map authored against an
    earlier frozen version -- the realistic case, where most `canonical_id`s still match and the
    differences read exactly like findings about the candidate -- was accepted in silence.

    One function for both documents rather than a check beside each, because they make the same
    claim in the same two fields and two spellings of it are two chances for one to be forgotten.
    """
    expected_id = contract_document.get("reference_id")
    expected_version = contract_document.get("version")
    if (declared.reference_id, declared.reference_version) == (expected_id, expected_version):
        return
    raise ComparisonError(
        REASON_REFERENCE_MISMATCH,
        f"the {label} is authored against reference {declared.reference_id!r} version "
        f"{declared.reference_version!r}, and the contract being compared against is "
        f"{expected_id!r} version {expected_version!r}",
    )


def _check_fact_kind(
    contract_document: Mapping[str, Any], join: expected_module.JoinConfiguration
) -> None:
    """Refuse a join selecting a fact kind this capability does not say it compares.

    The one binding between the contract's `oracle_capabilities[].compares_fact_kinds` and the
    `fact_kind` the expected projection is actually drawn by. Everything else about the join was
    checked -- its schema version, its capability, its reference id and version -- and this, the
    field that decides *which facts the comparison is about*, was checked against nothing.

    The capability is looked up by `capability_id` rather than unioned across the contract's
    capabilities: a contract may declare a symbol-table oracle beside this one, and a fact kind that
    other capability compares is not a fact kind *this* one does. `compares_fact_kinds` is required
    by the committed contract schema, which `_check_contract` has already enforced by the time this
    runs, so an absent list here means a declaration that named none -- reported as such rather than
    waved through.
    """
    declared: tuple[str, ...] = ()
    for capability in contract_document.get("oracle_capabilities") or []:
        if isinstance(capability, Mapping) and capability.get("capability_id") == CAPABILITY_ID:
            kinds = capability.get("compares_fact_kinds") or []
            declared = tuple(kind for kind in kinds if isinstance(kind, str))
            break
    if join.fact_kind in declared:
        return
    raise ComparisonError(
        REASON_FACT_KIND_NOT_COMPARED,
        f"the architecture-join configuration selects manifest facts of kind "
        f"{join.fact_kind!r}, and the contract's {CAPABILITY_ID!r} capability declares it compares "
        + (", ".join(repr(kind) for kind in declared) or "no fact kind at all"),
    )


def _read_manifest(
    contract_document: Mapping[str, Any], *, reference_root: Path
) -> Mapping[str, Any]:
    """The fact manifest the contract points at, refusing a stale one.

    The path is the contract's own `fact_manifest_ref.path`, resolved against the reference root --
    the directory the contract's own directory sits in, which is what that path is stated relative
    to. Deriving it that way rather than taking a second command-line argument is what makes the
    contract the single thing `--contract` names.

    The `content_hash` check is the same one `reference_input_builder` makes before it binds
    anything: a manifest whose bytes are not the ones the contract was authored against describes a
    different set of facts, and a comparison against it would silently be a comparison against
    another contract's expectations.
    """
    reference = contract_document.get("fact_manifest_ref") or {}
    relative = cast(str, reference.get("path"))  # required by the contract schema
    manifest_bytes, manifest = _read_document(
        reference_root / relative,
        unreadable=REASON_MANIFEST_UNREADABLE,
        not_yaml=REASON_MANIFEST_NOT_YAML,
        label="fact manifest",
    )
    actual = "sha256:" + _digest(manifest_bytes)
    declared = reference.get("content_hash")
    if declared != actual:
        raise ComparisonError(
            REASON_MANIFEST_STALE,
            f"the contract declares fact_manifest_ref.content_hash {declared!r} and the manifest "
            f"at {relative!r} hashes to {actual!r}",
        )
    if not isinstance(manifest, Mapping):
        raise ComparisonError(
            REASON_MANIFEST_NOT_YAML,
            f"the fact manifest at {relative!r} is not a mapping",
        )
    return manifest


def _check_record(document: Any) -> None:
    """Refuse a schema-validation record that is not one.

    `record.validate_record` is reused rather than a second reading of that committed schema -- the
    record is M3B-1a's artifact and its own module is where the rules about it live. Every issue is
    reported at once, because a record is hand-authored often enough (the licensed schema is
    operator-local, so CI's records are written by hand) that one problem per run would be its own
    small defeat.
    """
    if not isinstance(document, Mapping):
        raise ComparisonError(
            REASON_RECORD_UNUSABLE,
            f"a schema-validation record is a mapping, and this document is a "
            f"{type(document).__name__}",
        )
    try:
        record_module.validate_record(document)
    except record_module.RecordError as exc:
        raise ComparisonError(REASON_RECORD_UNUSABLE, str(exc)) from exc
