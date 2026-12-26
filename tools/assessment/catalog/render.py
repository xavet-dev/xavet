"""Render generated Markdown *views* of the `tools/assessment/catalog/*.yaml` catalogs.

The YAML catalogs are the normative machine-readable source (see `catalog/__init__.py`); the
Markdown files under `docs/` are always a generated view, never hand-edited. Each render function
here is pure (dict-in, string-out) so drift tests can assert `render_x(load_x()) ==
committed_markdown_text` without touching the filesystem inside the function itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from tools.assessment import catalog_loader

VOCABULARY_PATH = catalog_loader.VOCABULARY_PATH
CRITERIA_PATH = catalog_loader.CRITERIA_PATH
GATES_PATH = catalog_loader.GATES_PATH
INFORMATION_REQUEST_PATH = catalog_loader.INFORMATION_REQUEST_PATH
APPLICABILITY_MATRIX_PATH = catalog_loader.APPLICABILITY_MATRIX_PATH
FINDING_MAPPING_PATH = catalog_loader.FINDING_MAPPING_PATH

DOCS_DIR = Path(__file__).resolve().parents[3] / "docs"
VOCABULARY_DOC_PATH = DOCS_DIR / "assessment-vocabulary.md"
CRITERIA_DOC_PATH = DOCS_DIR / "assessment-criteria-index.md"
GATES_DOC_PATH = DOCS_DIR / "assessment-gates-v0.1.md"
INFORMATION_REQUEST_DOC_PATH = DOCS_DIR / "sut-developer-information-request.md"
APPLICABILITY_MATRIX_DOC_PATH = DOCS_DIR / "assessment-applicability-matrix.md"
FINDING_MAPPING_DOC_PATH = DOCS_DIR / "assessment-finding-mapping.md"

_GENERATED_NOTICE = (
    "<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->"
)


def load_vocabulary(path: Path = VOCABULARY_PATH) -> dict[str, Any]:
    """Load and parse `vocabulary.yaml` as a plain dict, preserving key order."""
    with Path(path).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def render_vocabulary_markdown(vocabulary: dict[str, Any]) -> str:
    """Render the vocabulary catalog dict as the committed `assessment-vocabulary.md` text.

    Deterministic: iterates `$defs` and each entry's `enum` in file order, so re-rendering the same
    data always produces byte-identical output.
    """
    catalog = vocabulary["catalog"]
    lines: list[str] = [
        "# XAVET Assessment Vocabulary",
        "",
        f"**Catalog:** `{catalog['id']}` v{catalog['version']}",
        "",
        _GENERATED_NOTICE,
        "",
        "Normative machine-readable source: `tools/assessment/catalog/vocabulary.yaml`.",
        "",
        vocabulary.get("description", "").strip(),
        "",
    ]

    for name, entry in vocabulary["$defs"].items():
        lines.append(f"## `{name}`")
        lines.append("")
        lines.append(entry["description"].strip())
        lines.append("")
        lines.append("| Value | Meaning |")
        lines.append("|---|---|")
        x_values = entry["x-values"]
        for value in entry["enum"]:
            lines.append(f"| `{value}` | {x_values[value].strip()} |")
        lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _regenerate_vocabulary_doc() -> None:
    vocabulary = load_vocabulary()
    VOCABULARY_DOC_PATH.write_text(render_vocabulary_markdown(vocabulary), encoding="utf-8")


def load_criteria(path: Path = CRITERIA_PATH) -> dict[str, Any]:
    """Load and parse `criteria.yaml` as a plain dict, preserving key order.

    Delegates to `catalog_loader.load_criteria` -- `criteria.yaml` is plain data, never part of the
    JSON Schema registry, so `catalog_loader.py` owns the actual loading logic. This wrapper exists
    so `render.py` exposes a uniform `load_x`/`render_x_markdown` pair per catalog, mirroring
    `load_vocabulary`/`render_vocabulary_markdown` above.
    """
    return catalog_loader.load_criteria(path)


def render_criteria_index_markdown(criteria: dict[str, Any]) -> str:
    """Render the criteria catalog dict as the committed `assessment-criteria-index.md` text.

    Deterministic: iterates `criteria` in file order, so re-rendering the same data always produces
    byte-identical output. Criteria (`kind: criterion`) are grouped by `domain` under their own
    subheading; disqualifiers (`kind: disqualifier`) get their own trailing section.
    """
    catalog = criteria["catalog"]
    entries = criteria["criteria"]
    criterion_entries = [entry for entry in entries if entry["kind"] == "criterion"]
    disqualifier_entries = [entry for entry in entries if entry["kind"] == "disqualifier"]

    lines: list[str] = [
        "# XAVET Assessment Criteria Index",
        "",
        f"**Catalog:** `{catalog['id']}` v{catalog['version']}",
        "",
        _GENERATED_NOTICE,
        "",
        "Normative machine-readable source: `tools/assessment/catalog/criteria.yaml`. Rationale and "
        "full descriptions remain authoritative in `docs/assessment-criteria-catalog.md`; this index "
        "is a machine-checked id/hard-gate view, not a restatement of that prose.",
        "",
        "## Criteria",
        "",
    ]

    domains: list[str] = []
    for entry in criterion_entries:
        if entry["domain"] not in domains:
            domains.append(entry["domain"])

    for domain in domains:
        lines.append(f"### {domain}")
        lines.append("")
        lines.append("| Id | Title | Hard gate |")
        lines.append("|---|---|---|")
        for entry in criterion_entries:
            if entry["domain"] != domain:
                continue
            hard_gate = "yes" if entry["hard_gate"] else "no"
            lines.append(f"| `{entry['id']}` | {entry['title'].strip()} | {hard_gate} |")
        lines.append("")

    lines.append("## Overlay -- disqualifying conditions (hard gates)")
    lines.append("")
    lines.append("| Id | Title |")
    lines.append("|---|---|")
    for entry in disqualifier_entries:
        lines.append(f"| `{entry['id']}` | {entry['title'].strip()} |")
    lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _regenerate_criteria_index_doc() -> None:
    criteria = load_criteria()
    CRITERIA_DOC_PATH.write_text(render_criteria_index_markdown(criteria), encoding="utf-8")


def load_gates(path: Path = GATES_PATH) -> dict[str, Any]:
    """Load and parse `gates.yaml` as a plain dict, preserving key order.

    Delegates to `catalog_loader.load_gates` -- `gates.yaml` is plain data, never part of the JSON
    Schema registry, so `catalog_loader.py` owns the actual loading logic. This wrapper exists so
    `render.py` exposes a uniform `load_x`/`render_x_markdown` pair per catalog, mirroring
    `load_vocabulary`/`load_criteria` above.
    """
    return catalog_loader.load_gates(path)


def _describe_effect(effect: dict[str, Any]) -> str:
    """Render one gate's `on_trigger`/`on_pass` structured effect as a short, deterministic
    prose fragment for the summary table -- never hand-typed independently of the YAML, so a
    catalog change can never silently drift from the rendered doc."""
    parts: list[str] = []
    if effect["primary_claim_effect"] == "reject":
        parts.append("Reject the Engineering System claim")
    else:
        parts.append("Claim not rejected by this gate")
    if effect.get("decision_state_cap"):
        parts.append(f"cap at {effect['decision_state_cap']}")
    if effect.get("dependent_tests"):
        parts.append(f"dependent tests `{effect['dependent_tests']['status']}`")
    return "; ".join(parts)


def render_gates_markdown(gates: dict[str, Any]) -> str:
    """Render the gate catalog dict as the committed `assessment-gates-v0.1.md` text.

    Deterministic: iterates `gates` in file order, so re-rendering the same data always produces
    byte-identical output. Each gate's triggered-effect summary is derived from `on_trigger`
    itself (`_describe_effect`), never restated by hand -- the machine-readable catalog is the
    single source for what a triggered/passed gate actually does.
    """
    catalog = gates["catalog"]
    lines: list[str] = [
        "# XAVET Assessment Gates v0.1",
        "",
        f"**Catalog:** `{catalog['id']}` v{catalog['version']}",
        "",
        _GENERATED_NOTICE,
        "",
        "Normative machine-readable source: `tools/assessment/catalog/gates.yaml`. The definitions "
        "of the gates and the gate-to-verdict table are authoritative in "
        '`docs/assessment-methodology.md`, section "Mandatory gates"; this is a machine-checked '
        "structured-effect view, interpreted by a two-stage evaluator "
        "(`tools/assessment/gates.py`): a pure `GateDecision` and a separately-attributed "
        "`GateObservation`.",
        "",
        "## Gate catalog",
        "",
        "| Gate | Criteria | Trigger | Effect when triggered |",
        "|---|---|---|---|",
    ]

    for gate in gates["gates"]:
        criteria_links = ", ".join(f"`{c}`" for c in gate["criteria_links"])
        effect = _describe_effect(gate["on_trigger"])
        lines.append(
            f"| `{gate['id']}` | {criteria_links} | {gate['trigger_description'].strip()} "
            f"| {effect} |"
        )
    lines.append("")

    for gate in gates["gates"]:
        lines.append(f"### `{gate['id']}` -- {gate['title'].strip()}")
        lines.append("")
        lines.append(f"**Trigger:** {gate['trigger_description'].strip()}")
        lines.append("")
        lines.append(f"**Criteria:** {', '.join(f'`{c}`' for c in gate['criteria_links'])}")
        lines.append("")
        lines.append(f"**Effect when triggered:** {_describe_effect(gate['on_trigger'])}")
        lines.append("")
        lines.append(f"**Effect when passed:** {_describe_effect(gate['on_pass'])}")
        lines.append("")
        if gate.get("note"):
            lines.append(gate["note"].strip())
            lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _regenerate_gates_doc() -> None:
    gates = load_gates()
    GATES_DOC_PATH.write_text(render_gates_markdown(gates), encoding="utf-8")


def load_information_request(path: Path = INFORMATION_REQUEST_PATH) -> dict[str, Any]:
    """Load and parse `information-request.yaml` as a plain dict, preserving key order.

    Delegates to `catalog_loader.load_information_request` -- `information-request.yaml` is plain
    data, never part of the JSON Schema registry -- mirroring `load_criteria`/`load_gates` above.
    """
    return catalog_loader.load_information_request(path)


def _question_section(field_id: str) -> str:
    """The top-level `sut-profile.schema.json` field a question's `field_id` belongs to, e.g.
    `"layers.operations.paths.path_id"` -> `"layers"`. Used only to group the rendered table into
    per-section subheadings; never affects `schema_pointer`/`profile_path_template` themselves."""
    return field_id.split(".", 1)[0]


def render_information_request_markdown(information_request: dict[str, Any]) -> str:
    """Render the Information Request catalog dict as the committed
    `sut-developer-information-request.md` text.

    Deterministic: iterates `questions` in file order (grouped into per-section subheadings by each
    question's top-level SUT Profile field, without reordering within a section), so re-rendering
    the same data always produces byte-identical output.
    """
    catalog = information_request["catalog"]
    questions = information_request["questions"]
    coverage_exceptions = information_request.get("coverage_exceptions", [])

    lines: list[str] = [
        "# SUT Developer Information Request",
        "",
        f"**Catalog:** `{catalog['id']}` v{catalog['version']}",
        "",
        _GENERATED_NOTICE,
        "",
        "Normative machine-readable source: `tools/assessment/catalog/information-request.yaml`. "
        "Every leaf field of `tools/assessment/schemas/sut-profile.schema.json` is covered here by "
        "a question's `schema_pointer`, or is listed in that catalog's `coverage_exceptions` with a "
        "written justification -- see `tools/assessment/tests/test_information_request_coverage.py`.",
        "",
        "`schema_pointer` and `profile_path_template` both locate the same SUT Profile field; "
        "`profile_path_template` is the JSONPath-flavoured form for a person filling out an actual "
        "profile document.",
        "",
        "## Questions",
        "",
    ]

    sections: list[str] = []
    for question in questions:
        section = _question_section(question["field_id"])
        if section not in sections:
            sections.append(section)

    for section in sections:
        lines.append(f"### `{section}`")
        lines.append("")
        lines.append("| Field id | Question | Mandatory | Schema pointer |")
        lines.append("|---|---|---|---|")
        for question in questions:
            if _question_section(question["field_id"]) != section:
                continue
            mandatory = "yes" if question["mandatory"] else "no"
            lines.append(
                f"| `{question['field_id']}` | {question['prose'].strip()} | {mandatory} "
                f"| `{question['schema_pointer']}` |"
            )
        lines.append("")

    lines.append("## Coverage exceptions")
    lines.append("")
    if coverage_exceptions:
        lines.append("| Schema pointer | Justification |")
        lines.append("|---|---|")
        for exception in coverage_exceptions:
            lines.append(
                f"| `{exception['schema_pointer']}` | {exception['justification'].strip()} |"
            )
        lines.append("")
    else:
        lines.append(
            "None as of this catalog version -- every `sut-profile.schema.json` leaf field is "
            "directly question-covered."
        )
        lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _regenerate_information_request_doc() -> None:
    information_request = load_information_request()
    INFORMATION_REQUEST_DOC_PATH.write_text(
        render_information_request_markdown(information_request), encoding="utf-8"
    )


def load_applicability_matrix(path: Path = APPLICABILITY_MATRIX_PATH) -> dict[str, Any]:
    """Load and parse `applicability-matrix.yaml` as a plain dict, preserving key order.

    Delegates to `catalog_loader.load_applicability_matrix` -- `applicability-matrix.yaml` is plain
    data, never part of the JSON Schema registry -- mirroring `load_criteria`/`load_gates`/
    `load_information_request` above.
    """
    return catalog_loader.load_applicability_matrix(path)


def _applies_to_shape(applies_to: Any) -> str:
    """Which of the four documented `applies_to` shapes an entry uses -- `"global"`, `"layers"`,
    `"layers+operations"`, or `"condition"` -- used only to group the rendered table into
    subsections, mirroring the classification `test_applicability_matrix.py` checks structurally."""
    if applies_to == "global":
        return "global"
    if isinstance(applies_to, dict):
        if "condition" in applies_to:
            return "condition"
        if "operations" in applies_to:
            return "layers+operations"
        if "layers" in applies_to:
            return "layers"
    raise ValueError(f"applies_to is not one of the four documented shapes: {applies_to!r}")


def render_applicability_matrix_markdown(matrix: dict[str, Any]) -> str:
    """Render the applicability-matrix catalog dict as the committed
    `assessment-applicability-matrix.md` text.

    Deterministic: iterates `criterion_applicability` in file order within each shape group (global
    / layer-scoped / layer+operation-scoped / condition-scoped), then `gate_applicability` in file
    order, so re-rendering the same data always produces byte-identical output.
    """
    catalog = matrix["catalog"]
    criterion_entries = matrix["criterion_applicability"]
    gate_entries = matrix["gate_applicability"]

    grouped: dict[str, list[dict[str, Any]]] = {
        "global": [],
        "layers": [],
        "layers+operations": [],
        "condition": [],
    }
    for entry in criterion_entries:
        grouped[_applies_to_shape(entry["applies_to"])].append(entry)

    lines: list[str] = [
        "# XAVET Applicability Matrix",
        "",
        f"**Catalog:** `{catalog['id']}` v{catalog['version']}",
        "",
        _GENERATED_NOTICE,
        "",
        "Normative machine-readable source: `tools/assessment/catalog/applicability-matrix.yaml`. "
        "For every `criteria.yaml` id, how it is scoped to the claimed SUT layers/operations of a "
        "resolved SUT Profile (`tools/assessment/scope_resolver.py`); for every `gates.yaml` gate "
        "id, whether its scope is mandatory- or applicable-operation-based, per that gate's own "
        "normative wording.",
        "",
        "## Criterion applicability",
        "",
        "### Global",
        "",
        "Always applicable, no scoping.",
        "",
        "| Id |",
        "|---|",
    ]
    for entry in grouped["global"]:
        lines.append(f"| `{entry['criterion_id']}` |")
    lines.append("")

    lines.append("### Layer-scoped")
    lines.append("")
    lines.append("Applicable iff any listed layer has at least one `applicable: true` operation.")
    lines.append("")
    lines.append("| Id | Layers |")
    lines.append("|---|---|")
    for entry in grouped["layers"]:
        layers = ", ".join(f"`{layer}`" for layer in entry["applies_to"]["layers"])
        lines.append(f"| `{entry['criterion_id']}` | {layers} |")
    lines.append("")

    lines.append("### Layer + operation-scoped")
    lines.append("")
    lines.append(
        "Applicable only if one of the listed operations is claimed `applicable: true` on any "
        "listed layer."
    )
    lines.append("")
    lines.append("| Id | Layers | Operations |")
    lines.append("|---|---|---|")
    for entry in grouped["layers+operations"]:
        applies_to = entry["applies_to"]
        layers = ", ".join(f"`{layer}`" for layer in applies_to["layers"])
        operations = ", ".join(f"`{operation}`" for operation in applies_to["operations"])
        lines.append(f"| `{entry['criterion_id']}` | {layers} | {operations} |")
    lines.append("")

    lines.append("### Condition-scoped")
    lines.append("")
    lines.append(
        "Applicable only if the profile-wide condition holds, evaluated only over "
        "`applicable: true` claims."
    )
    lines.append("")
    lines.append("| Id | Condition |")
    lines.append("|---|---|")
    for entry in grouped["condition"]:
        lines.append(f"| `{entry['criterion_id']}` | `{entry['applies_to']['condition']}` |")
    lines.append("")

    lines.append("## Gate applicability")
    lines.append("")
    lines.append(
        "`scope_basis: mandatory` -- operations claimed `applicable: true AND mandatory: true`. "
        "`scope_basis: applicable` -- operations claimed `applicable: true`, regardless of "
        "`mandatory`."
    )
    lines.append("")
    lines.append("| Gate | Scope basis |")
    lines.append("|---|---|")
    for entry in gate_entries:
        lines.append(f"| `{entry['gate_id']}` | {entry['scope_basis']} |")
    lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _regenerate_applicability_matrix_doc() -> None:
    matrix = load_applicability_matrix()
    APPLICABILITY_MATRIX_DOC_PATH.write_text(
        render_applicability_matrix_markdown(matrix), encoding="utf-8"
    )


def load_finding_mapping_catalog(path: Path = FINDING_MAPPING_PATH) -> dict[str, Any]:
    """Load the validated `finding-mapping.yaml` whole.

    Delegates to `catalog_loader.load_finding_mapping_catalog`, not to `load_finding_mapping`: the
    view needs the header and the rationales, which the consumers' projection drops.
    """
    return catalog_loader.load_finding_mapping_catalog(path)


def render_finding_mapping_markdown(finding_mapping: dict[str, Any]) -> str:
    """Render the finding-mapping catalog dict as the committed `assessment-finding-mapping.md`
    text. Deterministic: iterates `mappings` in file order."""
    catalog = finding_mapping["catalog"]
    lines: list[str] = [
        "# XAVET Finding Mapping",
        "",
        f"**Catalog:** `{catalog['id']}` v{catalog['version']}",
        "",
        _GENERATED_NOTICE,
        "",
        "Normative machine-readable source: `tools/assessment/catalog/finding-mapping.yaml`. For "
        "every `architecture_finding_kind` of the vocabulary, the criteria and gates a finding of "
        "that kind bears on. A row is the widest reach of its kind: a finding is attributed only "
        "to those of the row's ids that the bound test case also lists.",
        "",
        "A kind with no gate reaches none: G0-G5 are determined by observed facts an operator "
        "records, not by comparison findings.",
        "",
        "| Finding kind | Criteria | Gates | Rationale |",
        "|---|---|---|---|",
    ]
    for row in finding_mapping["mappings"]:
        criteria = ", ".join(f"`{c}`" for c in row["criterion_ids"]) or "none"
        gates = ", ".join(f"`{g}`" for g in row["gate_ids"]) or "none"
        lines.append(f"| `{row['kind']}` | {criteria} | {gates} | {row['rationale'].strip()} |")
    lines.append("")

    return "\n".join(lines).rstrip("\n") + "\n"


def _regenerate_finding_mapping_doc() -> None:
    finding_mapping = load_finding_mapping_catalog()
    FINDING_MAPPING_DOC_PATH.write_text(
        render_finding_mapping_markdown(finding_mapping), encoding="utf-8"
    )


if __name__ == "__main__":  # pragma: no cover - manual regeneration entrypoint
    _regenerate_vocabulary_doc()
    print(f"wrote {VOCABULARY_DOC_PATH}")
    _regenerate_criteria_index_doc()
    print(f"wrote {CRITERIA_DOC_PATH}")
    _regenerate_gates_doc()
    print(f"wrote {GATES_DOC_PATH}")
    _regenerate_information_request_doc()
    print(f"wrote {INFORMATION_REQUEST_DOC_PATH}")
    _regenerate_applicability_matrix_doc()
    print(f"wrote {APPLICABILITY_MATRIX_DOC_PATH}")
    _regenerate_finding_mapping_doc()
    print(f"wrote {FINDING_MAPPING_DOC_PATH}")
