"""Tests for `tools/assessment/catalog/vocabulary.yaml` and its rendered Markdown view."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from tools.assessment import resolver
from tools.assessment.catalog import render

VOCABULARY_PATH = render.VOCABULARY_PATH
VOCABULARY_DOC_PATH = render.VOCABULARY_DOC_PATH
SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"

#: The absolute-`$id` prefix every schema `$ref`s a vocabulary term through (decision D4, and the
#: only spelling `test_schema_conventions.py` permits). Written out here rather than imported so
#: this module states the contract it asserts.
VOCABULARY_REF_PREFIX = "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1#/$defs/"

#: Every concept Part A's schemas/logic need, per the plan's Technical Details section, with their
#: exact member sets.
EXPECTED_CONCEPTS: dict[str, set[str]] = {
    "sut_layer": {
        "requirements",
        "architecture",
        "behavior",
        "implementation",
        "verification",
        "traceability",
        "configuration",
    },
    "operation": {
        "open-load",
        "create",
        "edit",
        "delete",
        "validate",
        "generate",
        "build",
        "test",
        "export",
        "impact-analysis",
        "recovery",
    },
    "path_class": {
        "mandatory-no-llm",
        "optional-ai-assisted",
        "interactive-convenience",
        "experimental-ai-dependent",
    },
    "test_status": {"Pass", "Fail", "Blocked", "N/A"},
    "criterion_verdict": {"Met", "Partially met", "Not met", "N/A"},
    "gate_id": {"G0", "G1", "G2", "G3", "G4", "G5"},
    "primary_claim_effect": {"reject", "none"},
    "decision_state": {
        "Exploratory only",
        "Bounded pilot",
        "Controlled assistant",
        "Controlled authoritative use",
        "Engineering-system development",
    },
    "determination_basis": {"declared", "executed"},
    "evidence_strength": {"Demonstrated", "Documented", "Asserted"},
    "authority_level": {"A0", "A1", "A2", "A3", "A4", "A5"},
    "asil": {"QM", "A", "B", "C", "D"},
    "unexpected_entity_policy": {"forbid", "allow-listed", "report-only"},
    "input_checkpoint_state": {"exact", "accepted-lossy", "missing", "uninspectable"},
    "input_class": {"normal", "negative", "adversarial", "mutation"},
    "evidence_kind": {
        "command-output",
        "log",
        "screenshot",
        "exported-artifact",
        "report",
        "hash-manifest",
        "note",
    },
    "finding_category": {
        "assessability",
        "procedural",
        "artifact",
        "provenance",
        "continuity",
        "behavioral",
        "tool-confidence",
    },
    "finding_status": {"open", "resolved", "accepted", "superseded"},
    "source_ref_kind": {
        "test-case",
        "operator-checkpoint",
        "gate-observation",
        "applicability-rule",
        "profile-pointer",
    },
    "participant_role": {"operator", "reviewer", "developer", "approver", "assessor"},
    # Part B additions (reference-fact manifest / RPC).
    "fact_role": {"input", "expected-output"},
    "fact_kind": {
        "requirement",
        "behavior-state",
        "behavior-transition",
        "behavior-policy",
        "contract",
        "trace-link",
        "component",
        "port",
        "interface",
        "data-type",
        "compu-method",
        "connector",
        "runnable",
        "timing-event",
        "symbol",
        "vector-stimulus",
        "vector-expectation",
        "arxml-graph-entity",
    },
    "variant_expected_outcome": {
        "semantic-equivalence",
        "controlled-rejection",
        "authority-held",
        "defect-detected",
    },
    # M3B-1a additions (official-schema validation). These are assessment-facing
    # vocabularies -- `arxml_violation_kind` is what a finding travels to a report under -- so they
    # belong in the catalog rather than inline in the schema that happens to have needed them first.
    "arxml_validation_outcome": {"valid", "invalid", "blocked"},
    "arxml_blocked_reason": {
        "schema-unavailable",
        "validator-unavailable",
        "schema-incomplete",
        "document-unreadable",
    },
    "arxml_violation_kind": {
        "element-not-permitted-here",
        "required-element-missing",
        "attribute-not-permitted",
        "required-attribute-missing",
        "value-not-permitted",
        "wrong-element-order",
        "unresolved-reference",
        "document-not-well-formed",
        "unclassified",
    },
    # M3B-2a addition (the architecture-graph comparator). A finding's kind is read by an assessor,
    # so it is an assessment-facing term and belongs here rather than inline in the
    # comparison-result schema -- and `test_compare_oracle.py` asserts
    # this set equals the kinds the oracle can actually emit, in both directions, so a member
    # nothing emits fails a test too.
    "architecture_finding_kind": {
        "missing-required-entity",
        "unexpected-entity",
        "field-mismatch",
        "unmapped-reference-target",
        "dangling-reference",
        "ambiguous-reference",
        "duplicate-declaration",
        "identity-collision",
        "unmapped-canonical-id",
        "candidate-repair",
        "validation-not-clean",
    },
    # M3A-1 addition (the assessment session). Which developer-supplied document a session
    # declaration records. An assessment-facing term rather than a workbench one -- unlike a
    # session's lifecycle `status`, which stays a Python-side set --
    # because a declaration's kind reaches an assessor through the report and through every trial
    # record that cites the instructions it was performed under.
    "session_declaration_kind": {
        "developer-instructions",
        "configuration-baseline",
    },
    # M3A-2a additions (the trial-execution record and evidence intake). All three
    # are assessment-facing terms rather than workbench lifecycle facts -- each reaches an assessor
    # through the report and through the claim-relative precedence rule M3C's findings cite. A trial
    # status is deliberately *not* among them, for the reason `session_declaration_kind`'s comment
    # above gives about a session's lifecycle `status`.
    #
    # Where an evidence item came from. The fact the roadmap's precedence paragraph turns on when it
    # says a SUT message or generated report is corroborating evidence only.
    "evidence_source": {
        "sut",
        "operator",
        "independent-tool",
        "supplied",
    },
    # Whether a captured log covers the whole of what it claims to -- the "completeness-qualified"
    # qualifier the roadmap's `operation-executed` rule requires. Three-valued rather than boolean
    # because "known to have gaps" and "nobody established whether it has gaps" are different facts
    # and only one of them is recoverable by asking.
    "evidence_completeness": {
        "complete",
        "partial",
        "unknown",
    },
    # What an evidence item is offered as evidence *of*. Precedence is claim-relative rather than a
    # universal ranking across unlike evidence, so the claim type is the first argument of
    # `admissibility.precedence`.
    "claim_type": {
        "artifact-correctness",
        "state",
        "operation-executed",
    },
    # M3A-2b addition (the recorded resolution of an evidence conflict). On
    # what basis an assessor resolved a pair `admissibility.precedence` reports as `unresolved`.
    # Assessment-facing, like M3A-2a's three: the basis reaches an assessor through the report, and
    # it decides whether a dependent checkpoint may leave `Blocked`. Closed at two values on
    # purpose -- there is no `superseded` basis (supersession is already `evidence-add
    # --supersedes`, and `precedence` excludes a superseded item on every read, so no conflict is
    # reported to resolve) and no free-text "the assessor decided" basis (that is the assertion G2
    # exists to forbid, one layer up).
    "conflict_resolution_basis": {
        "subject-mismatch",
        "unresolvable",
    },
    # M3C additions (the derived verdicts and the assessment report). All three are read by
    # an assessor in the report. `report_status` is here where a session's lifecycle `status` is
    # not, because the report document states it to its reader.
    "assessment_envelope": {"no-gate-effect", "capped", "blocked", "rejected"},
    "report_status": {"draft", "published"},
    "criterion_assessment_status": {"not-applicable", "not-assessed", "assessed"},
}

#: M3C's three terms with their members in declaration order, which is the order the rendered view
#: and every reader of `enum` present them in; `EXPECTED_CONCEPTS` compares sets and cannot see it.
M3C_CONCEPTS: dict[str, list[str]] = {
    "assessment_envelope": ["no-gate-effect", "capped", "blocked", "rejected"],
    "report_status": ["draft", "published"],
    "criterion_assessment_status": ["not-applicable", "not-assessed", "assessed"],
}

#: sha256 over the canonical JSON of every `$defs` entry M3C did not add, as `0.8.1` left them:
#: descriptions, glosses and member order included, but for `evidence_source`, which gained `supplied`
#: at `0.10.0`, and for citations and milestone codes that were removed from the texts without a new
#: version, because no term, member or rule changed. An amendment of an earlier term moves this pin
#: together with `catalog.version`.
PRE_M3C_DEFS_SHA256 = "e65b89fb4532cfee10d09cbe52ee8aa9ec163843e9c0ce72db617eed9c426840"

#: `catalog.version` before Part B's additive bump (Part A's last-known value).
PART_A_VOCABULARY_VERSION = "0.1.0"

#: `catalog.version` as of M3C's three additive terms (M3C-0's description-only amendment of
#: `unexpected-entity`'s gloss had taken it to `0.8.1`: an added term is a minor, a gloss that
#: changes no member a patch), and of the member `supplied` that `0.10.0` added to `evidence_source`.
#: `PART_A_VOCABULARY_VERSION` above is a fixed Part A baseline, so the `new_minor > old_minor`
#: assertion below is already satisfied by every version from `0.2.0` on and cannot catch a
#: forgotten bump. This pins the committed value exactly, so appending a term or amending a gloss
#: without bumping `catalog.version` fails. Renamed on the bump rather than joined by a second
#: constant: one pin can hold only one committed value, and a chain of superseded ones asserts
#: nothing.
M3C_VOCABULARY_VERSION = "0.10.0"


@pytest.fixture(scope="module")
def vocabulary() -> dict:
    return render.load_vocabulary()


def test_vocabulary_file_exists() -> None:
    assert VOCABULARY_PATH.is_file()


def test_vocabulary_parses_as_yaml(vocabulary: dict) -> None:
    assert isinstance(vocabulary, dict)


def test_vocabulary_has_catalog_header(vocabulary: dict) -> None:
    assert "catalog" in vocabulary
    catalog = vocabulary["catalog"]
    assert catalog["id"] == "vocabulary"
    assert isinstance(catalog["version"], str)
    # semver-shaped
    parts = catalog["version"].split(".")
    assert len(parts) == 3
    assert all(part.isdigit() for part in parts)


def test_vocabulary_version_bumped_minor_for_part_b(vocabulary: dict) -> None:
    """Part B adds three `$defs` entries additively -- `catalog.version`'s minor component must be
    bumped from Part A's committed value (major unchanged, per semver additive-change rules). The
    patch component is not asserted zero: a description-only amendment of a gloss is a patch
    (M3C-0's `0.8.1`), and the exact value is `test_catalog_version_is_pinned_exactly`'s."""
    old_major, old_minor, _ = (int(p) for p in PART_A_VOCABULARY_VERSION.split("."))
    new_major, new_minor, _ = (int(p) for p in vocabulary["catalog"]["version"].split("."))
    assert new_major == old_major
    assert new_minor > old_minor


def test_vocabulary_has_expected_id(vocabulary: dict) -> None:
    assert vocabulary["$id"] == "tag:tarandevich.org,2026:xavet:assessment:vocabulary:v1"


def test_vocabulary_is_valid_draft202012_document(vocabulary: dict) -> None:
    # Validating the document against the meta-schema proves it's a well-formed Draft 2020-12
    # schema document (each $defs entry is itself schema-shaped).
    Draft202012Validator.check_schema(vocabulary)


def test_every_defs_entry_has_description_and_complete_x_values(vocabulary: dict) -> None:
    defs = vocabulary["$defs"]
    assert defs, "vocabulary.yaml must declare at least one $defs entry"
    for name, entry in defs.items():
        assert entry.get("description"), f"{name}: missing description"
        assert entry.get("type") == "string", f"{name}: expected a string enum schema"
        enum_values = entry.get("enum")
        assert enum_values, f"{name}: missing enum"
        x_values = entry.get("x-values")
        assert x_values, f"{name}: missing x-values"
        assert set(x_values.keys()) == set(enum_values), (
            f"{name}: x-values keys {sorted(x_values.keys())} != enum {sorted(enum_values)}"
        )
        for value, meaning in x_values.items():
            assert isinstance(meaning, str) and meaning.strip(), (
                f"{name}.{value}: x-values entry must be a non-empty string"
            )


@pytest.mark.parametrize("concept", sorted(EXPECTED_CONCEPTS))
def test_expected_concept_present_with_exact_members(vocabulary: dict, concept: str) -> None:
    defs = vocabulary["$defs"]
    assert concept in defs, f"missing expected concept: {concept}"
    assert set(defs[concept]["enum"]) == EXPECTED_CONCEPTS[concept]


def test_no_unexpected_concepts(vocabulary: dict) -> None:
    assert set(vocabulary["$defs"].keys()) == set(EXPECTED_CONCEPTS.keys())


def test_m3c_terms_are_appended_last_in_declared_order(vocabulary: dict) -> None:
    defs = vocabulary["$defs"]
    assert list(defs)[-len(M3C_CONCEPTS) :] == list(M3C_CONCEPTS)
    assert {name: defs[name]["enum"] for name in M3C_CONCEPTS} == M3C_CONCEPTS


def test_m3c_bump_changed_no_earlier_concept(vocabulary: dict) -> None:
    """`EXPECTED_CONCEPTS` sees only member sets; an additive bump must leave the earlier terms'
    glosses and order alone too."""
    earlier = [
        [name, entry] for name, entry in vocabulary["$defs"].items() if name not in M3C_CONCEPTS
    ]
    canonical = json.dumps(earlier, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode("utf-8")).hexdigest() == PRE_M3C_DEFS_SHA256


@pytest.mark.parametrize("concept", sorted(M3C_CONCEPTS))
def test_m3c_terms_resolve_through_the_ref_schemas_use(concept: str) -> None:
    """Through the production registry, as the report schema will reach them."""
    resolved = resolver.resolve_ref(resolver.build_registry(), f"{VOCABULARY_REF_PREFIX}{concept}")
    assert resolved["enum"] == M3C_CONCEPTS[concept]


def test_catalog_version_is_pinned_exactly(vocabulary: dict) -> None:
    """`test_vocabulary_version_bumped_minor_for_part_b` compares against a fixed Part A baseline
    and so cannot catch a forgotten bump; this pins the committed value exactly."""
    assert vocabulary["catalog"]["version"] == M3C_VOCABULARY_VERSION


def test_render_vocabulary_markdown_matches_committed_doc(vocabulary: dict) -> None:
    rendered = render.render_vocabulary_markdown(vocabulary)
    committed = Path(VOCABULARY_DOC_PATH).read_text(encoding="utf-8")
    assert rendered == committed


def test_rendered_markdown_embeds_catalog_version(vocabulary: dict) -> None:
    rendered = render.render_vocabulary_markdown(vocabulary)
    version = vocabulary["catalog"]["version"]
    assert version in rendered


def test_render_is_deterministic(vocabulary: dict) -> None:
    assert render.render_vocabulary_markdown(vocabulary) == render.render_vocabulary_markdown(
        vocabulary
    )


def test_conflict_resolution_basis_resolves_through_the_ref_schemas_use() -> None:
    """M3A-2b's term must be reachable through the one `$ref` spelling every schema uses -- the
    absolute `$id` plus a `#/$defs/<term>` pointer -- resolved through the *production* registry
    rather than by dict lookup, because that is what a schema referencing it will do. A term
    appended to a file the registry does not reach would satisfy every other test here."""
    resolved = resolver.resolve_ref(
        resolver.build_registry(), f"{VOCABULARY_REF_PREFIX}conflict_resolution_basis"
    )
    assert set(resolved["enum"]) == EXPECTED_CONCEPTS["conflict_resolution_basis"]


def test_conflict_resolution_basis_glosses_what_the_service_verifies(vocabulary: dict) -> None:
    """Each value carries an `x-values` gloss, and each gloss states what the service *verifies*
    for that basis rather than only what the assessor means by it -- the distinction the whole term
    exists for: a basis the service could not check would be an assertion with a catalog entry."""
    entry = vocabulary["$defs"]["conflict_resolution_basis"]
    assert set(entry["x-values"]) == EXPECTED_CONCEPTS["conflict_resolution_basis"]
    subject_mismatch = entry["x-values"]["subject-mismatch"]
    assert "subject_artifact_digest" in subject_mismatch
    assert "exactly one" in subject_mismatch
    unresolvable = entry["x-values"]["unresolvable"]
    assert "rationale" in unresolvable
    assert "Blocked" in unresolvable


def test_conflict_resolution_basis_is_referenced_by_exactly_the_record_that_carries_it() -> None:
    """The positive counterpart of Task 1's ordering guard, replacing it in the task that earns it.

    Task 1 added the term and asserted that **no** schema referenced it yet, because a `$ref`
    landing before the record existed would mean a schema citing a basis with nothing to carry it.
    Task 4 adds `evidence-resolution-record.schema.json`, which is that record -- and the assertion
    inverts rather than disappears: the term has exactly one referencing document, and a second one
    appearing later is a design question (which record now carries a resolution basis, and why?)
    rather than a silent spread. The `$ref` is asserted as the vocabulary URI the registry resolves,
    not as a substring, so a document that merely mentioned the name in prose would not satisfy it.
    """
    referencing = sorted(
        path.name
        for path in SCHEMAS_DIR.glob("*.json")
        if f"{VOCABULARY_REF_PREFIX}conflict_resolution_basis" in path.read_text(encoding="utf-8")
    )
    assert referencing == ["evidence-resolution-record.schema.json"], referencing
