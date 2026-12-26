"""The source scans and the lists they are held to, shared by the `test_m2da_acceptance*.py` files.

`_CLI_REACHABLE_SERVICE_CALLS` and `_NON_CLI_SERVICE_FUNCTIONS`, which the comments of
`_PUBLIC_SERVICE_FUNCTIONS` name, are in `test_m2da_acceptance.py`.
"""

from __future__ import annotations

import ast
from pathlib import Path

from tools.assessment.workbench import (
    assessment_session,
    bound_plan,
    checkpoint_records,
    checkpoint_service,
    checkpoint_view_service,
    comparison_service,
    declaration_service,
    evidence_service,
    gate_service,
    input_checkpoint_service,
    intake_service,
    participant_register,
    participant_service,
    plan_freeze_service,
    plan_service,
    report_assembly,
    report_service,
    resolution_service,
    scope_service,
    session_close_service,
    session_comparisons,
    session_declarations,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    trial_records,
    trial_service,
    workspace,
    workspace_repair,
)

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
WORKBENCH_DIR = ASSESSMENT_DIR / "workbench"
#: M3B-1a's package. It does not exist yet at Task 1 -- `rglob` over a missing directory yields
#: nothing, which is exactly the state the converted guards must be green in.
ARXML_DIR = ASSESSMENT_DIR / "arxml"

#: The public application-service surface: every function M2Db's protocol layer and M2Dc's parity
#: suite are expected to call, named explicitly rather than discovered, so a silent rename or
#: removal fails here.
_PUBLIC_SERVICE_FUNCTIONS = (
    workspace.init_workspace,
    workspace.open_workspace,
    workspace.validate_workspace,
    workspace_repair.repair_workspace,
    intake_service.import_profile,
    intake_service.import_reference_material,
    intake_service.get_profile_view,
    intake_service.load_profile,
    intake_service.load_reference_material,
    scope_service.get_scope_view,
    plan_service.build_plan,
    plan_service.get_plan_review_view,
    plan_service.review_plan,
    plan_freeze_service.freeze_plan,
    plan_service.derive_finding_attribution,
    plan_service.render_projections,
    # M3A-1's session services: the seven CLI-reachable verbs, `declaration_kinds` (which the CLI
    # calls to build `--kind`'s choices), `read_session` (the manifest read every session service
    # re-reads through) and `declaration_object_name` (the naming rule they share), all declared in
    # `_NON_CLI_SERVICE_FUNCTIONS`. `load_declarations` and `required_instruction_refs` are named
    # below on `session_declarations` and `bound_plan`: M3A-2a Task 1 moved them down so
    # `trial_service` can read the frozen initial state and the bound plan's test cases without
    # importing a service above it.
    session_service.init_session,
    participant_service.add_participant,
    declaration_service.declare,
    session_service.open_session,
    session_view_service.get_session_view,
    session_view_service.validate_session,
    session_repair_service.repair_session,
    session_service.read_session,
    session_service.declaration_object_name,
    session_service.declaration_kinds,
    # M3A-1's session *domain* functions, which live on `bound_plan`, `participant_register` and
    # `session_manifest` rather than on the service because they are logic over a loaded layout or a
    # register rather than a service over a root. Pinned here all the same: they are public, M3A-2
    # builds every record's attribution on `resolve_attribution`, and Task 13 asked for them to be
    # classified rather than left as the one public surface no guard names.
    bound_plan.bound_artifact_path,
    bound_plan.read_bound_artifact,
    bound_plan.verify_plan_binding,
    participant_register.load_participant_register,
    participant_register.participant_by_id,
    participant_register.resolve_attribution,
    session_manifest.session_descriptor,
    # And the two shared readers M3A-2a Task 1 moved down beside them, for the reason that task
    # exists: `session_diagnostics` must be able to report trials and evidence while `trial_service`
    # reads the declarations and the bound plan, and one of those two directions has to be the
    # only one. These are attribute lookups, so a reader that moved back up fails at import.
    session_declarations.load_declarations,
    bound_plan.required_instruction_refs,
    # M3A-2a Tasks 8 and 9's three recording services, CLI-reachable since Task 12 registered
    # `session trial-start`, `trial-action` and `trial-close` -- so they are in
    # `_CLI_REACHABLE_SERVICE_CALLS` rather than in `_NON_CLI_SERVICE_FUNCTIONS`. The two
    # shared trial readers beside them are non-CLI for good: `load_trial` is what every trial verb
    # resolves a `--trial` through and `load_trials` is what `session show` and `session validate`
    # report over, never an assessor directly.
    trial_service.start_trial,
    trial_service.record_action,
    trial_service.close_trial,
    trial_records.load_trial,
    trial_records.load_trials,
    # Task 11's two trial read surfaces, non-CLI for good beside the readers above: there is no
    # `trial-show` verb -- `session show` carries every trial and a second read surface at a
    # different granularity would be two shapes to keep in agreement -- so these are what
    # `session show`, `session validate` and `evidence_service`'s view read a session's trials
    # through.
    trial_records.load_trials_with_failures,
    trial_records.trial_summaries,
    # Task 10's evidence intake, CLI-reachable since Task 13 registered `session evidence-add` --
    # so it is in `_CLI_REACHABLE_SERVICE_CALLS`. `load_intakes` stays in
    # `_NON_CLI_SERVICE_FUNCTIONS` for good beside `load_trials` -- it takes a loaded layout rather
    # than a root, and is what the read views and `session validate` report over, never an assessor
    # directly.
    evidence_service.add_evidence,
    evidence_service.load_intakes,
    # Task 11's read views. `get_evidence_view` is `session evidence-show`, registered by Task 13;
    # `evidence_summaries` stays non-CLI for good beside `load_intakes`: it takes a loaded layout
    # and the trials already read, and is what `session show` and `session validate` report a
    # session's evidence through.
    evidence_service.get_evidence_view,
    evidence_service.evidence_summaries,
    # Task 13's three vocabulary accessors, on exactly the footing `session_service`'s
    # `declaration_kinds` is on and named here for its reason: `session evidence-add` builds
    # `--kind`, `--source` and `--completeness`'s choices by calling them when the parser is built,
    # so each is a public service function rather than a module constant and a rename would break
    # the CLI rather than a test somewhere downstream.
    evidence_service.evidence_kinds,
    evidence_service.evidence_sources,
    evidence_service.evidence_completeness_values,
    # M3A-2b Task 16's three input-checkpoint verbs, behind a service module of their own, and the
    # one vocabulary accessor that builds `--state`'s choices -- on exactly the footing
    # `evidence_kinds` is on and named here for its reason. All four are CLI-reachable since Task
    # 16 registered `session input-checkpoint-start`, `input-fact` and `input-checkpoint-close`,
    # so they are declared in `_CLI_REACHABLE_SERVICE_CALLS` rather than in
    # `_NON_CLI_SERVICE_FUNCTIONS`. The readers of `checkpoint_records` and the three later
    # recording verbs are classified in the tasks that give them a verb, per the same-task rule.
    input_checkpoint_service.start_input_checkpoint,
    input_checkpoint_service.record_input_fact,
    input_checkpoint_service.close_input_checkpoint,
    input_checkpoint_service.input_checkpoint_states,
    # M3A-2b Tasks 9-11 and 15's four recording and reading services, and Tasks 13 and 14's
    # `close_session` and `correct_participant`. All six are CLI-reachable since Task 17 registered
    # `session checkpoint`, `evidence-resolve`, `gate-record`, `checkpoint-show`, `close` and
    # `correct-participant`, so they are declared in `_CLI_REACHABLE_SERVICE_CALLS` rather
    # than in `_NON_CLI_SERVICE_FUNCTIONS`. The four vocabulary accessors are on exactly the footing
    # `evidence_kinds` is on and named here for its reason: `session checkpoint`,
    # `evidence-resolve` and `gate-record` build `--status`, `--claim-type`, `--basis` and
    # `--gate`'s choices by calling them when the parser is built, so each is a public service
    # function rather than a module constant and a rename would break the CLI rather than a test
    # somewhere downstream. `checkpoint_records`' readers stay unclassified until Task 19
    # settles the aggregate arithmetic, per the same-task rule.
    checkpoint_service.record_checkpoint,
    resolution_service.record_resolution,
    gate_service.record_gate,
    checkpoint_view_service.get_checkpoint_view,
    checkpoint_service.checkpoint_statuses,
    checkpoint_service.claim_types,
    resolution_service.resolution_bases,
    gate_service.gate_ids,
    session_close_service.close_session,
    participant_service.correct_participant,
    # M3A-2b Task 19: the record readers Tasks 8-11 and 15 left unclassified, because the same-task
    # rule puts a name in the task that gives it a *verb* and none of these gets one. They stay
    # non-CLI for good, for `load_trials`' and `load_intakes`' reason: each takes a loaded layout
    # rather than a root, and each is what the read views, `session close`'s completeness check and
    # `session validate` resolve a record through -- never an assessor directly. There is no
    # `input-checkpoint-show`, `resolution-show` or `gate-show` either: `session show` carries every
    # record and `checkpoint-show` is the one detail view, and a second read surface at a different
    # granularity would be two shapes to keep in agreement.
    checkpoint_records.load_input_checkpoints,
    checkpoint_records.current_input_checkpoint,
    # And its `*_with_failures` sibling (review round 5), on the same footing and for the same
    # reason: the reader `get_checkpoint_view` and `session close` take when a damaged inventory
    # must be one issue beside the records that loaded rather than instead of them.
    checkpoint_records.current_input_checkpoint_with_failures,
    checkpoint_records.load_checkpoints,
    checkpoint_records.load_checkpoints_with_failures,
    checkpoint_records.load_checkpoint,
    checkpoint_records.load_resolution,
    checkpoint_records.load_resolutions_with_failures,
    checkpoint_records.load_gate_records,
    checkpoint_records.load_gate_records_with_failures,
    # And the two public helpers M3A-2b added to the layers below it, on the same footing: Task 9's
    # trial back-reference writer -- `record_checkpoint` maintains `trial.checkpoint_refs` through
    # it, so the seam M3A-2a left existence-unchecked has exactly one writer -- and the bound plan's
    # control-point reader every checkpoint resolves `control_point_index` through.
    trial_service.append_checkpoint_ref,
    bound_plan.bound_control_points,
    # M3C Task 5's comparison readers, below the services so that the checkpoint and session
    # services can read comparisons without importing the service that records them.
    assessment_session.comparison_object_name,
    session_manifest.comparison_objects,
    session_comparisons.load_comparison_records,
    session_comparisons.current_comparisons,
    # M3C's two services and their shared read side, classified in Task 13 with the three verbs it
    # registered. Four functions are CLI-reachable: `session compare`, `verdicts`, and `report`'s two.
    # The other readers have no verb of their own.
    comparison_service.run_comparison,
    report_service.get_verdicts_view,
    report_service.render_report,
    report_service.publish_report,
    report_assembly.assemble_bundle,
    report_assembly.publication_detail,
    report_assembly.adoptable_publication,
)

#: Every `.py` file M2Da left under `workbench/`, **package markers included** -- the frozen baseline
#: `test_the_guard_actually_covers_every_workbench_module` measures its delta against. Frozen as a
#: literal rather than recomputed, because "M2Da's modules are all still covered" is exactly the
#: claim a recomputation from disk would stop making.
M2DA_WORKBENCH_MODULES = frozenset(
    {
        f"tools/assessment/workbench/{name}"
        for name in (
            "__init__.py",
            "audit.py",
            "commit.py",
            "errors.py",
            "intake_service.py",
            "lock.py",
            "plan_service.py",
            "scope_service.py",
            "storage.py",
            "workspace.py",
        )
    }
    | {
        f"tools/assessment/workbench/cli/{name}"
        for name in (
            "__init__.py",
            "_output.py",
            "intake_commands.py",
            "main.py",
            "plan_commands.py",
            "scope_commands.py",
            "workspace_commands.py",
        )
    }
)


def _sources_under(directory: Path) -> dict[str, str]:
    """Every `.py` file under `directory`, package markers included, by repo-relative path.

    A directory that does not exist yields nothing rather than raising -- `arxml/` is created in
    M3B-1a's task 2, and its guards are converted, green and non-vacuous in task 1.
    """
    return {
        str(path.relative_to(ASSESSMENT_DIR.parent.parent)).replace("\\", "/"): path.read_text(
            encoding="utf-8"
        )
        for path in sorted(directory.rglob("*.py"))
    }


def _module_sources() -> dict[str, str]:
    """Every `.py` file under `workbench/`, including the `__init__.py` package markers, by
    repo-relative path."""
    return _sources_under(WORKBENCH_DIR)


def _arxml_module_sources() -> dict[str, str]:
    """The same, for M3B-1a's `arxml/` package. Empty until that plan's task 2."""
    return _sources_under(ARXML_DIR)


def _guarded_module_sources() -> dict[str, str]:
    """Every module the guards of these files judge: `workbench/` **and** `arxml/`.

    M3B-1a Task 1 widened the scope rather than writing a second copy of the guards next door. The
    two packages are unrelated surfaces, but the properties asserted -- reference neutrality, a
    declared import surface, no later-milestone vocabulary -- are the same properties, and a second
    implementation of them would be free to drift from this one.
    """
    return {**_module_sources(), **_arxml_module_sources()}


def _docstring_constant_ids(tree: ast.AST) -> set[int]:
    """The `id()` of every string-literal node that is a module/class/function docstring.

    Docstrings legitimately name EPB as the illustrative reference (the modules explain *why* they
    do not depend on it), so the guards walk the AST rather than the raw text -- the same
    reasoning `test_m2c1_acceptance.py`/`test_m2c2_acceptance.py` document for their own identical
    guards. Plain `#` comments are not AST nodes at all and need no special-casing.
    """
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstring_ids.add(id(body[0].value))
    return docstring_ids


def _executable_string_literals(source: str) -> list[str]:
    """Every string literal in `source` that is not a docstring -- i.e. every one that is data the
    module actually computes with."""
    tree = ast.parse(source)
    docstring_ids = _docstring_constant_ids(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstring_ids
    ]


def _identifiers(source: str) -> set[str]:
    """Every name a module defines or uses: variables, attributes, parameters, functions, classes,
    imported names and keyword-argument names."""
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name)
    return names
