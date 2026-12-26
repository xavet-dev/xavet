"""M2Da acceptance suite.

Restates this plan's own deliverables list as executable assertions, one section per deliverable,
mirroring `test_m2c2_acceptance.py`'s shape: this module is deliberately specific to what **M2Da**
(the workbench application-service layer, the versioned workspace model, the audit/confirmation
boundary, and the complete `argparse` CLI) commits to right now -- the public surface of
`tools/assessment/workbench/` and `tools/assessment/workbench/cli/`, their **reference-neutrality**
and the lock-then-load/`root`-first signature discipline. The dependency and scope-creep guards, the
packaging exact-inventory and the delta sets later milestones declared are in
`test_m2da_acceptance_inventory.py`, whose docstring also says how each guard was reshaped for them.

**M2Da-only.** It does not restate the M2 exit condition (`test_m2_exit_conditions.py`), and it
asserts nothing about VS Code, VSIX packaging, Workspace Trust or CLI/extension parity -- all of
which are M2Db-2/M2Dc, explicitly out of this plan's scope. The end-to-end proof that the whole
stack works in both reference-intake modes lives in `test_workbench_epb.py`, its own Task 21
deliverable; this module is the deliverables restatement.

The reference-neutrality section is the load-bearing one. `workbench/` sits directly on top of the
reference-neutral M1/M2 core and is the layer most tempted to "just look up the EPB fact manifest"
or to reuse `test_assessment_package_builder_epb.py`'s `_finding_attribution_for` -- an EPB-specific
test helper keyed off a hard-coded `finding_id` map, which an early draft of the plan wrongly
suggested copying. Task 12 correctly did not, deriving `finding_attribution` generically instead, and
the guards below are what keep it that way: no `tools.harness` import, no reference id or reference
directory layout in any executable string literal, no `epb`-shaped identifier, and -- specifically --
no literal id map anywhere in the attribution derivation.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import re

import pytest

from tools.assessment.tests import _wheel_inventory
from tools.assessment.tests._module_scans import (
    _PUBLIC_SERVICE_FUNCTIONS,
    ASSESSMENT_DIR,
    M2DA_WORKBENCH_MODULES,
    WORKBENCH_DIR,
    _executable_string_literals,
    _guarded_module_sources,
    _identifiers,
)
from tools.assessment.workbench import (
    assessment_session,
    audit,
    bound_plan,
    checkpoint_records,
    checkpoint_rules,
    checkpoint_service,
    checkpoint_view_service,
    commit,
    comparison_service,
    declaration_service,
    errors,
    evidence_service,
    frozen_bundle,
    gate_service,
    input_checkpoint_service,
    intake_service,
    layout,
    lock,
    participant_register,
    participant_service,
    plan_freeze_service,
    plan_service,
    published_report,
    report_assembly,
    report_service,
    resolution_service,
    scope_service,
    session_close_checks,
    session_close_service,
    session_commit,
    session_comparisons,
    session_declarations,
    session_diagnostics,
    session_inspection,
    session_manifest,
    session_repair_service,
    session_service,
    session_view_service,
    storage,
    trial_records,
    trial_service,
    workspace,
    workspace_repair,
)
from tools.assessment.workbench.cli import (
    _output,
    _session_options,
    intake_commands,
    plan_commands,
    scope_commands,
    session_commands,
    session_evidence_commands,
    session_input_checkpoint_commands,
    session_lifecycle_commands,
    session_outcome_commands,
    session_report_commands,
    session_setup_commands,
    session_trial_commands,
    workspace_commands,
)
from tools.assessment.workbench.cli import main as cli_main

CLI_DIR = WORKBENCH_DIR / "cli"

#: Every module M2Da added, service layer and CLI, as import objects. The `__init__.py` files are
#: package markers with docstrings but no surface, and are checked separately.
_WORKBENCH_MODULES = (
    errors,
    workspace,
    storage,
    audit,
    commit,
    lock,
    intake_service,
    scope_service,
    plan_service,
    cli_main,
    _output,
    workspace_commands,
    intake_commands,
    scope_commands,
    plan_commands,
    # Split from `workspace` and `plan_service`.
    frozen_bundle,
    workspace_repair,
    plan_freeze_service,
    # M3A-1's session modules, declared here for the same reason M2Da's are: a silent rename or
    # removal must fail a test rather than surface as an import error somewhere downstream.
    layout,
    assessment_session,
    session_manifest,
    session_commit,
    bound_plan,
    participant_register,
    session_declarations,
    session_comparisons,
    published_report,
    session_service,
    participant_service,
    declaration_service,
    session_diagnostics,
    session_inspection,
    session_close_checks,
    session_close_service,
    session_view_service,
    session_repair_service,
    session_commands,
    _session_options,
    session_setup_commands,
    session_trial_commands,
    session_evidence_commands,
    session_input_checkpoint_commands,
    session_outcome_commands,
    session_report_commands,
    session_lifecycle_commands,
    # M3A-2a's recording services, declared the same way and in the task that creates each.
    trial_service,
    # Split from it.
    trial_records,
    evidence_service,
    # M3A-2b's fourth session lifecycle, declared here for the same reason and in the task that
    # settles the aggregate arithmetic of `test_m2da_acceptance_inventory.py`: Task 8 created the
    # module and Tasks 16 and 17 gave its verbs their pins, but the module-level guards this tuple
    # feeds -- every module has a docstring, first among them -- sum over the package rather than
    # over any one verb.
    checkpoint_service,
    # Split from it.
    checkpoint_records,
    checkpoint_rules,
    input_checkpoint_service,
    resolution_service,
    gate_service,
    checkpoint_view_service,
    # M3C Tasks 6 and 11.
    comparison_service,
    report_service,
    # Task 12.
    report_assembly,
)

#: The supporting primitives every service operation is built from -- storage, audit, commit and
#: locking. Public because M2Db's recovery/diagnostic paths read them, not merely because they exist.
_PUBLIC_PRIMITIVES = (
    storage.content_hash_hex,
    storage.content_digest,
    storage.write_content_addressed_object,
    storage.read_content_addressed_object,
    storage.atomic_replace_manifest,
    audit.audit_log_path,
    audit.audit_event_for_operation,
    audit.append_audit_event,
    audit.read_audit_log,
    commit.prepare_operation,
    commit.commit_workspace_change,
    lock.workspace_lock_path,
    lock.acquire_workspace_lock,
    lock.lock_holder,
)

#: The CLI's own public surface: the entry point, the parser builder, the renderer, and the
#: `register` of every command group **this module's baseline covers** -- M2Da's four plus M3A-1's
#: session group, whose verb modules each have a `register` of their own.
#: `arxml_commands.register` is deliberately absent, as every other arxml name is:
#: that layer is a declared delta here rather than part of the baseline, and its `register` is
#: pinned where the layer itself is, by `_arxml_doubles.py` calling it directly.
_PUBLIC_CLI_FUNCTIONS = (
    cli_main.main,
    cli_main.build_parser,
    _output.render,
    _output.render_json,
    _output.render_text,
    _output.render_document,
    workspace_commands.register,
    intake_commands.register,
    scope_commands.register,
    plan_commands.register,
    session_commands.register,
    session_setup_commands.register,
    session_trial_commands.register,
    session_evidence_commands.register,
    session_input_checkpoint_commands.register,
    session_outcome_commands.register,
    session_report_commands.register,
    session_lifecycle_commands.register,
)

#: The shared DTOs every `Result`-returning function above, and of `_PUBLIC_SERVICE_FUNCTIONS`
#: (`_module_scans.py`), is typed in terms of.
_PUBLIC_TYPES = (errors.Issue, errors.Result, errors.WorkbenchError, workspace.WorkspaceLayout)

#: Every mutating service entry point, with the actor-attributed ones marked. All of them take the
#: workspace `root` as their first positional parameter -- never a caller-held `WorkspaceLayout` --
#: because they lock first and load *inside* the lock.
_MUTATING_SERVICE_FUNCTIONS = (
    workspace.init_workspace,
    workspace_repair.repair_workspace,
    intake_service.import_profile,
    intake_service.import_reference_material,
    plan_service.build_plan,
    plan_service.review_plan,
    plan_freeze_service.freeze_plan,
    # M3A-1's five. They take the session root first and load the layout inside their own lock,
    # exactly as M2Da's do -- the session root is a different root, not a different protocol.
    session_service.init_session,
    participant_service.add_participant,
    declaration_service.declare,
    session_service.open_session,
    session_repair_service.repair_session,
    # M3A-2a's recording services. A different root's *phase*, not a different protocol: they take
    # the session root first and load the layout inside their own lock, exactly as the five above.
    trial_service.start_trial,
    trial_service.record_action,
    trial_service.close_trial,
    # And Task 10's, which takes the same root first and locks before it loads. It is not
    # consequential in the `--confirm` sense: taking an item in is additive and correctable by
    # taking in a superseding one, exactly as `declare` is correctable by re-declaring.
    evidence_service.add_evidence,
    # M3A-2b's eight, grown here rather than in Tasks 8-14 because this tuple is one of the two
    # aggregates over the whole service boundary and Tasks 13, 14 and 17 each deferred it by name.
    # The three input-checkpoint verbs and the three recording verbs take the session root first
    # and load inside their own lock, exactly as M3A-2a's do; `close_session` and
    # `participant_service.correct_participant` have the same shape.
    input_checkpoint_service.start_input_checkpoint,
    input_checkpoint_service.record_input_fact,
    input_checkpoint_service.close_input_checkpoint,
    checkpoint_service.record_checkpoint,
    resolution_service.record_resolution,
    gate_service.record_gate,
    session_close_service.close_session,
    participant_service.correct_participant,
    # M3C's two, the same shape.
    comparison_service.run_comparison,
    report_service.publish_report,
)

#: The consequential operations the roadmap requires an explicit confirmation for.
_CONFIRMED_SERVICE_FUNCTIONS = (
    workspace_repair.repair_workspace,
    plan_service.review_plan,
    plan_freeze_service.freeze_plan,
    # M3A-1's two consequential session operations: opening freezes the register, the declarations
    # and the plan binding beyond further change, and repairing rewrites the manifest and appends to
    # the audit log.
    session_service.open_session,
    session_repair_service.repair_session,
    # M3A-2a's one consequential recording operation: closing a trial is terminal for it -- no
    # further action can be recorded against it -- and a further attempt at the same test case is a
    # new trial rather than an edit of the closed one. `trial-start` and `trial-action` are additive
    # and correctable by appending, exactly like `add-participant` and `declare`, and take none.
    trial_service.close_trial,
    # M3A-2b's one: `closed` is terminal for the session, as `frozen` is for a workspace -- every
    # recording verb refuses afterwards with `session-closed` and the remedy for a session closed in
    # error is a new session against the same frozen plan. The three input-checkpoint verbs and the
    # three record verbs take no confirmation for `trial-start`'s reason: each is additive and
    # correctable by re-recording or by superseding. Neither does `correct-participant`, which is
    # itself the correction of a pre-`open` typo and refuses with `session-open` after.
    session_close_service.close_session,
    # M3C's one: a published report is immutable and a session publishes one. A comparison takes no
    # confirmation, because a second one supersedes it.
    report_service.publish_report,
)


# --------------------------------------------------------------------------
# "every new public function importable/documented"
# --------------------------------------------------------------------------


_ALL_PUBLIC_CALLABLES = _PUBLIC_SERVICE_FUNCTIONS + _PUBLIC_PRIMITIVES + _PUBLIC_CLI_FUNCTIONS


def test_every_public_workbench_function_is_importable_and_callable():
    for fn in _ALL_PUBLIC_CALLABLES:
        assert callable(fn), fn


def test_every_public_workbench_function_has_a_docstring():
    for fn in _ALL_PUBLIC_CALLABLES:
        assert fn.__doc__ and fn.__doc__.strip(), f"{fn.__qualname__} has no docstring"


def test_every_public_type_is_importable_and_documented():
    for cls in _PUBLIC_TYPES:
        assert isinstance(cls, type), cls
        assert cls.__doc__ and cls.__doc__.strip(), f"{cls.__name__} has no docstring"
    assert issubclass(errors.WorkbenchError, Exception)


def test_every_workbench_module_including_the_package_markers_has_a_module_docstring():
    for module in _WORKBENCH_MODULES:
        assert module.__doc__ and module.__doc__.strip(), module.__name__
    for path in (WORKBENCH_DIR / "__init__.py", CLI_DIR / "__init__.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert ast.get_docstring(tree), path


#: M2Da's four command groups, in the order `--help` lists them.
M2DA_COMMAND_GROUPS = ("workspace", "intake", "scope", "plan")

#: The groups added after M2Da, declared exactly as every other delta in this file is: created in
#: the same commit as the module that registers the group. M3A-1 Task 12 added `session`, whose
#: seven verbs conduct an assessment against a workspace's frozen plan of record from a root of its
#: own; M3B-1a Task 6 added `arxml`, whose single verb checks a document against a schema the
#: operator supplies and touches no workspace at all.
_EXPECTED_COMMAND_GROUP_DELTA = ("session", "arxml")


def test_the_command_tree_is_complete_every_group_is_wired_to_a_module():
    """ "Complete CLI" made executable: no group is declared and left unimplemented.

    M3B-1a Task 6 converted the exact list the same way every other M2Da pin was converted: M2Da's
    four groups are still there, **in order and at the front**, plus exactly the declared delta. A
    later milestone may add a group; it may not quietly drop, reorder or rename one of these four.
    """
    names = [group.name for group in cli_main.COMMAND_GROUPS]

    assert names[: len(M2DA_COMMAND_GROUPS)] == list(M2DA_COMMAND_GROUPS)
    assert names[len(M2DA_COMMAND_GROUPS) :] == list(_EXPECTED_COMMAND_GROUP_DELTA)
    for group in cli_main.COMMAND_GROUPS:
        assert group.module is not None, group.name
        assert callable(getattr(group.module, "register", None)), group.name


#: Every `<group> <verb>` pair the CLI is complete at, named rather than discovered. Task 17's own
#: note added `workspace show` for exactly this criterion -- `open_workspace` was otherwise
#: unreachable from the command line.
_EXPECTED_VERBS = {
    "workspace init",
    "workspace show",
    "workspace validate",
    "workspace repair",
    "intake import-profile",
    "intake import-reference",
    "intake show",
    "scope show",
    "plan build",
    "plan review",
    "plan freeze",
}

#: The verbs added after M2Da, one declared delta per group in `_EXPECTED_COMMAND_GROUP_DELTA`.
#: M3B-1a Task 6 added `arxml validate`, M3B-1b Task 6 added `arxml read` and M3B-2a Task 7 added
#: `arxml compare`; M3A-1 Task 12 added the seven `session` verbs. All of them are deltas rather
#: than entries above because "eleven verbs in four groups" is what M2Da shipped. The *group* delta
#: grows beside this one only when a group is added: a fourth `arxml` verb would be a verb, not a
#: group, and this is where the two are kept apart.
_EXPECTED_VERB_DELTA = {
    "arxml validate",
    "arxml read",
    "arxml compare",
    "session init",
    "session add-participant",
    "session declare",
    "session open",
    "session show",
    "session validate",
    "session repair",
    # M3A-2a Task 12's three trial verbs. Flat and hyphenated for the reason every `session` verb
    # is: `CommandRegistrar.add` registers exactly one verb level and no group in this tree nests.
    "session trial-start",
    "session trial-action",
    "session trial-close",
    # M3A-2a Task 13's two evidence verbs, flat and hyphenated for the same reason. There is
    # deliberately no `trial-show` beside `evidence-show`: `session show` carries every trial, and
    # a second read surface at a different granularity would be two shapes to keep in agreement.
    "session evidence-add",
    "session evidence-show",
    # M3A-2b Task 16's three input-checkpoint verbs, flat and hyphenated for the same reason.
    # Three verbs rather than one file handed over, because no supported workflow requires
    # hand-editing a machine-readable artifact -- the input checkpoint is built the way
    # the trial record is.
    "session input-checkpoint-start",
    "session input-fact",
    "session input-checkpoint-close",
    # M3A-2b Task 17's six, flat and hyphenated for the same reason. The three that record what an
    # open session's trials and evidence *mean* for the assessment, the read surface over all four
    # new record kinds, the session's own terminal transition, and the declaring-phase correction
    # M3A-1 deferred until the complete set of records attributing through the register existed.
    "session checkpoint",
    "session evidence-resolve",
    "session gate-record",
    "session checkpoint-show",
    "session close",
    "session correct-participant",
    # M3C Task 13's three.
    "session compare",
    "session verdicts",
    "session report",
}

#: Which application-service functions each command module drives. Two verbs reach two functions:
#: `plan review` (`--confirm` selects `review_plan`; without it the read-only view) and
#: `session report` (`--publish` selects `publish_report`; without it the draft).
_CLI_REACHABLE_SERVICE_CALLS = {
    "workspace_commands.py": {
        "workspace.init_workspace",
        "workspace.open_workspace",
        "workspace.validate_workspace",
        "workspace_repair.repair_workspace",
    },
    "intake_commands.py": {
        "intake_service.import_profile",
        "intake_service.import_reference_material",
        "intake_service.get_profile_view",
    },
    "scope_commands.py": {"scope_service.get_scope_view"},
    "plan_commands.py": {
        "plan_service.build_plan",
        "plan_service.get_plan_review_view",
        "plan_service.review_plan",
        "plan_freeze_service.freeze_plan",
    },
    # The entry module of the `session` group: it registers the verb modules and calls no service.
    "session_commands.py": set(),
    # The option helpers the `session` modules share: they read arguments and call no service.
    "_session_options.py": set(),
    "session_setup_commands.py": {
        # `declaration_kinds` is a *function* rather than a module constant, so `--kind`'s closed
        # set is read from the vocabulary when the parser is built rather than when the module is
        # imported -- which is also what keeps this map able to stay the exact equality M2Da wrote
        # it as, instead of a scan narrowed to callables.
        "session_service.declaration_kinds",
        "session_service.init_session",
        "participant_service.add_participant",
        "declaration_service.declare",
        "session_service.open_session",
        # M3A-2b Task 17's declaring-phase register write.
        "participant_service.correct_participant",
    },
    "session_trial_commands.py": {
        # M3A-2a Task 12's three trial verbs. A second service module behind one command group is
        # new here and is the point of the two-service split: `session_service` governs the
        # session's transition from `new` to `open`, and `trial_service` governs what an open
        # session records.
        "trial_service.start_trial",
        "trial_service.record_action",
        "trial_service.close_trial",
    },
    "session_evidence_commands.py": {
        # M3A-2a Task 13's two evidence verbs, behind a third service module. The three accessors
        # beside them are here for `session_service.declaration_kinds`' reason and are functions
        # for the same one: `--kind`, `--source` and `--completeness`'s closed sets are read from
        # the vocabulary when the parser is built rather than when the module is imported.
        "evidence_service.add_evidence",
        "evidence_service.get_evidence_view",
        "evidence_service.evidence_kinds",
        "evidence_service.evidence_sources",
        "evidence_service.evidence_completeness_values",
    },
    "session_input_checkpoint_commands.py": {
        # M3A-2b Task 16's three input-checkpoint verbs, behind the first of the checkpoint
        # services: the session's fourth lifecycle, which records what an open session's trials and
        # evidence **mean for the assessment**. `input_checkpoint_states` is beside them for
        # `declaration_kinds`' reason and is a function for the same one -- `--state`'s closed set
        # is read from the vocabulary when the parser is built rather than when the module is
        # imported.
        "input_checkpoint_service.start_input_checkpoint",
        "input_checkpoint_service.record_input_fact",
        "input_checkpoint_service.close_input_checkpoint",
        "input_checkpoint_service.input_checkpoint_states",
    },
    "session_outcome_commands.py": {
        # Four of M3A-2b Task 17's six verbs, the checkpoint services' -- the three that record
        # a control-point outcome, a conflict resolution and a gate determination, and the read
        # surface over all four new record kinds. The four vocabulary accessors beside them are
        # here for `declaration_kinds`' reason and are functions for the same one: `--status`,
        # `--claim-type`, `--basis` and `--gate`'s closed sets are read from the vocabulary when the
        # parser is built rather than when the module is imported.
        "checkpoint_service.record_checkpoint",
        "resolution_service.record_resolution",
        "gate_service.record_gate",
        "checkpoint_view_service.get_checkpoint_view",
        "checkpoint_service.checkpoint_statuses",
        "checkpoint_service.claim_types",
        "resolution_service.resolution_bases",
        "gate_service.gate_ids",
    },
    "session_report_commands.py": {
        # M3C Task 13's three verbs, behind a fifth and a sixth service module.
        "comparison_service.run_comparison",
        "report_service.get_verdicts_view",
        "report_service.render_report",
        "report_service.publish_report",
    },
    "session_lifecycle_commands.py": {
        "session_view_service.get_session_view",
        "session_view_service.validate_session",
        "session_repair_service.repair_session",
        # M3A-2b Task 17's `close`: the session's own last transition, in a module of its own.
        "session_close_service.close_session",
    },
}

#: The public service functions that are deliberately *not* CLI verbs: shared readers and derivation
#: helpers M2Db's protocol layer and this plan's own services call, never an assessor directly.
_NON_CLI_SERVICE_FUNCTIONS = frozenset(
    {
        "load_profile",
        "load_reference_material",
        "derive_finding_attribution",
        "render_projections",
        # M3A-1's shared session readers and helpers. `read_session` is the manifest read every
        # session service re-reads through and `declaration_object_name` is the naming rule the
        # writers and the readers share; both are called by `open_session` and by the view, never by
        # an assessor directly.
        "read_session",
        "declaration_object_name",
        # And the public surface of the modules below it (`bound_plan`, `participant_register`,
        # `session_manifest`, `session_declarations`): the plan-binding reads and the
        # register reads that the session services are built on, plus `resolve_attribution`, M3A-2's
        # attribution entry point -- which has no verb until there is a record to attribute, and the
        # two shared readers M3A-2a Task 1 moved down onto them (`load_declarations`,
        # `required_instruction_refs`), which `open_session`, the view and `trial_service` all call.
        "bound_artifact_path",
        "read_bound_artifact",
        "verify_plan_binding",
        "load_participant_register",
        "participant_by_id",
        "resolve_attribution",
        "session_descriptor",
        "load_declarations",
        "required_instruction_refs",
        # M3C Task 5's comparison readers, internal for the same reason: they take a loaded layout.
        "comparison_object_name",
        "comparison_objects",
        "load_comparison_records",
        "current_comparisons",
        # M3A-2a Tasks 8 and 9's three trial verbs are *not* here: Task 12 registered
        # `session trial-start`, `trial-action` and `trial-close`, so they are CLI-reachable in fact
        # and are declared in `_CLI_REACHABLE_SERVICE_CALLS` above.
        #
        # Task 9's two trial readers, which stay here for good: they take a loaded layout
        # rather than a root, exactly as `load_profile` and `load_reference_material` do, and are
        # what the writing verbs and (from Task 11) the read views resolve a trial through.
        "load_trial",
        "load_trials",
        # Task 11's collecting trial reader and the summaries built on it, here for good for the
        # same reason and one more: this plan registers no `trial-show`, because `session show`
        # carries every trial and a second read surface at a different granularity would be two
        # shapes to keep in agreement.
        "load_trials_with_failures",
        "trial_summaries",
        # M3A-2a Task 10's `add_evidence` and Task 11's `get_evidence_view` are *not* here: Task 13
        # registered `session evidence-add` and `session evidence-show`, so they are CLI-reachable
        # in fact and are declared in `_CLI_REACHABLE_SERVICE_CALLS` above -- as are the three
        # vocabulary accessors that build their choices.
        #
        # Task 10's reader stays here for good for `load_trials`' reason: it takes a loaded layout
        # rather than a root, and is what the read views resolve a session's evidence through.
        "load_intakes",
        # And the summaries `session show` and `session validate` report evidence through, which
        # stay here for `load_intakes`' reason: a loaded layout, never a root.
        "evidence_summaries",
        # M3A-2b Tasks 16 and 17's nine verbs (3 + 6) and five vocabulary accessors are *not* here:
        # they are CLI-reachable in fact and declared in `_CLI_REACHABLE_SERVICE_CALLS` above.
        #
        # Task 19 classifies M3A-2b's record readers, the public functions of `checkpoint_records`,
        # here for good for `load_trials`' reason: a loaded layout rather than a root, and what the
        # read views, `session close`'s completeness check and `session validate` resolve a record
        # through, never an assessor directly.
        "load_input_checkpoints",
        "current_input_checkpoint",
        "current_input_checkpoint_with_failures",
        "load_checkpoints",
        "load_checkpoints_with_failures",
        "load_checkpoint",
        "load_resolution",
        "load_resolutions_with_failures",
        "load_gate_records",
        "load_gate_records_with_failures",
        # And the two public helpers M3A-2b added to the layers below it: the trial back-reference
        # writer `record_checkpoint` maintains `trial.checkpoint_refs` through, and the bound plan's
        # control-point reader a checkpoint resolves `control_point_index` through. Both take a
        # loaded layout or an already-read test case, and both are internal to the recording path.
        "append_checkpoint_ref",
        "bound_control_points",
        # M3C's readers without a verb. The comparisons are shown by the report and the session's
        # own views, and `report_assembly` is what `report_service` and `session repair` share.
        "assemble_bundle",
        "publication_detail",
        "adoptable_publication",
    }
)


def _leaf_verbs() -> set[str]:
    """Every `<group> <verb>` pair the built parser actually accepts."""
    verbs: set[str] = set()
    stack: list[tuple[argparse.ArgumentParser, str]] = [(cli_main.build_parser(), "")]
    while stack:
        parser, prefix = stack.pop()
        for action in parser._actions:
            if not isinstance(action, argparse._SubParsersAction):
                continue
            for name, sub in action.choices.items():
                path = f"{prefix} {name}".strip()
                if any(isinstance(a, argparse._SubParsersAction) for a in sub._actions):
                    stack.append((sub, path))
                else:
                    verbs.add(path)
    return verbs


def test_the_command_tree_offers_exactly_the_documented_verbs():
    """The group-level check above says every group has a module; this says every group has the
    verbs it promised. A group wired up but left with half its tree is a CLI that is not complete.

    Subset-plus-exact-delta since M3B-1a Task 6, like every other converted pin here: M2Da's eleven
    must all still be reachable, and the difference must be exactly what a later plan declared.
    """
    verbs = _leaf_verbs()

    assert _EXPECTED_VERBS <= verbs
    assert verbs - _EXPECTED_VERBS == _EXPECTED_VERB_DELTA


def test_every_cli_reachable_service_function_is_wired_to_its_group():
    """Reachability, AST-level rather than by grep: each group module calls its service through the
    module attribute (Task 20's convention), so the attribute accesses *are* the wiring. A service
    function that exists but no verb ever calls is not part of a complete CLI."""
    service_modules = {
        "workspace": workspace,
        "workspace_repair": workspace_repair,
        "intake_service": intake_service,
        "scope_service": scope_service,
        "plan_service": plan_service,
        "plan_freeze_service": plan_freeze_service,
        "session_service": session_service,
        "participant_service": participant_service,
        "declaration_service": declaration_service,
        "session_view_service": session_view_service,
        "session_close_service": session_close_service,
        "session_repair_service": session_repair_service,
        # M3A-2a Task 12: the `session` group is the first command group driving two service
        # modules, so the scan has to know the second one exists -- otherwise its calls are simply
        # invisible and the equality below passes while the wiring goes unchecked. Task 13 added
        # the third for the same reason.
        "trial_service": trial_service,
        # Split from it; no verb calls it, and a call would be wiring this map has to see.
        "trial_records": trial_records,
        "evidence_service": evidence_service,
        # M3A-2b Task 16 added the fourth, for the reason the third was added: a command module's
        # calls onto a service module this map does not know are simply invisible to the scan, so
        # the equality below would pass while the wiring went unchecked.
        "checkpoint_service": checkpoint_service,
        # Split from it.
        "input_checkpoint_service": input_checkpoint_service,
        "resolution_service": resolution_service,
        "gate_service": gate_service,
        "checkpoint_view_service": checkpoint_view_service,
        # M3C Task 13 added the fifth and the sixth.
        "comparison_service": comparison_service,
        "report_service": report_service,
    }

    wired: dict[str, set[str]] = {}
    for name in _CLI_REACHABLE_SERVICE_CALLS:
        tree = ast.parse((CLI_DIR / name).read_text(encoding="utf-8"))
        wired[name] = {
            f"{node.value.id}.{node.attr}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in service_modules
        }

    assert wired == _CLI_REACHABLE_SERVICE_CALLS

    # And the two halves account for the whole public service surface -- nothing is quietly neither
    # CLI-reachable nor declared an internal.
    reachable = {call.split(".", 1)[1] for calls in wired.values() for call in calls}
    assert reachable | _NON_CLI_SERVICE_FUNCTIONS == {
        fn.__name__ for fn in _PUBLIC_SERVICE_FUNCTIONS
    }
    assert not (reachable & _NON_CLI_SERVICE_FUNCTIONS)


def test_every_session_command_module_is_in_the_service_call_scan():
    """The scan reads only the files its map names, so a `session` module missing from the map would
    call any service unseen."""
    on_disk = {path.name for path in CLI_DIR.glob("*session*.py")}

    assert on_disk == {name for name in _CLI_REACHABLE_SERVICE_CALLS if "session" in name}


def test_the_documented_exit_codes_exist_and_are_distinct():
    codes = (
        cli_main.EXIT_SUCCESS,
        cli_main.EXIT_ISSUE,
        cli_main.EXIT_USAGE,
        cli_main.EXIT_INTERNAL,
    )
    assert codes == (0, 1, 2, 3)


# --------------------------------------------------------------------------
# "lock-then-load ordering, root-first signatures, explicit confirmation" -- the shape of the
# application-service boundary M2Db consumes, asserted at the signature level.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("fn", _MUTATING_SERVICE_FUNCTIONS, ids=lambda fn: fn.__qualname__)
def test_every_mutating_service_takes_root_first_and_never_a_caller_held_layout(fn):
    """Lock, then load *inside* the lock: a public mutating signature that accepted an
    already-loaded `WorkspaceLayout` would be a load-then-lock race by construction."""
    params = inspect.signature(fn).parameters

    assert list(params)[0] == "root"
    assert "layout" not in params


@pytest.mark.parametrize(
    "fn",
    _MUTATING_SERVICE_FUNCTIONS + (plan_service.derive_finding_attribution,),
    ids=lambda fn: fn.__qualname__,
)
def test_every_audited_operation_names_its_actor_as_a_keyword_only_argument(fn):
    params = inspect.signature(fn).parameters

    assert "actor" in params
    assert params["actor"].kind == inspect.Parameter.KEYWORD_ONLY
    assert params["actor"].default is inspect.Parameter.empty


@pytest.mark.parametrize("fn", _CONFIRMED_SERVICE_FUNCTIONS, ids=lambda fn: fn.__qualname__)
def test_every_consequential_operation_requires_an_explicit_confirmation(fn):
    """The roadmap's explicit-confirmation requirement: `confirmed` is required and keyword-only,
    so it can never be supplied positionally by accident or defaulted to `True`."""
    params = inspect.signature(fn).parameters

    assert "confirmed" in params
    assert params["confirmed"].kind == inspect.Parameter.KEYWORD_ONLY
    assert params["confirmed"].default is inspect.Parameter.empty


def test_no_service_function_accepts_a_path_to_load_resolver_code_from():
    """SUT-controlled code is never executed. `arxml_resolver` exists on `build_plan` as an
    in-process callable for a caller that already has one, and materialized-mode intake is what
    makes it unnecessary -- but nothing anywhere takes a *name* or *path* to import one from."""
    resolver_parameter = inspect.signature(plan_service.build_plan).parameters["arxml_resolver"]
    assert resolver_parameter.default is None
    for fn in _PUBLIC_SERVICE_FUNCTIONS + _PUBLIC_CLI_FUNCTIONS:
        for name in inspect.signature(fn).parameters:
            assert "plugin" not in name, (fn.__qualname__, name)
            assert "resolver_path" not in name, (fn.__qualname__, name)
            assert "import_path" not in name, (fn.__qualname__, name)


# --------------------------------------------------------------------------
# "reference-neutrality guard over workbench/ and workbench/cli/ -- no tools.harness import, no
# hard-coded reference id/layout, and specifically no EPB-specific identifier or id map anywhere"
# --------------------------------------------------------------------------


def test_the_guard_actually_covers_every_workbench_module():
    """The guards below are only worth what they cover: assert the file set is the whole package,
    every directory, so a module added later cannot quietly escape them.

    M2Db-1 Task 1 kept this an **exact** claim rather than weakening it to a subset check: M2Da's
    files must all still be covered, and the delta must be exactly the declared protocol surface --
    substantive modules plus package markers, since this scan (unlike the packaging inventory's)
    deliberately reads markers too.

    M3B-1a Task 1 added a second declared delta the same way, for `arxml/`. The guard is what makes
    "the guards below cover every module" true rather than merely intended: a module in a package
    nobody thought to scan is a module none of them ever read.
    """
    covered = set(_guarded_module_sources())
    declared_protocol_surface = (
        _wheel_inventory.EXPECTED_PROTOCOL_MODULES
        | _wheel_inventory.EXPECTED_PROTOCOL_PACKAGE_MARKERS
    )
    declared_arxml_surface = (
        _wheel_inventory.EXPECTED_ARXML_MODULES
        | _wheel_inventory.EXPECTED_ARXML_PACKAGE_MARKERS
        | _wheel_inventory.EXPECTED_ARXML_CLI_MODULES
    )
    # M3A-1 Task 1 adds a third declared surface the same way, for the modules the assessment
    # session brings into `workbench/` -- starting with the layout mixin M2Da's commit protocol is
    # generalized onto.
    declared_session_surface = _wheel_inventory.EXPECTED_SESSION_MODULES
    # Cleanup 4b adds a fourth, for what it splits out of M2Da's own services.
    declared_workspace_surface = _wheel_inventory.EXPECTED_WORKSPACE_MODULES

    assert M2DA_WORKBENCH_MODULES <= covered
    assert covered - M2DA_WORKBENCH_MODULES == (
        declared_protocol_surface
        | declared_arxml_surface
        | declared_session_surface
        | declared_workspace_surface
    )


def test_no_workbench_module_imports_tools_harness():
    """`tools.harness` is the EPB-specific reference tooling. The workbench takes already-loaded
    plain dicts/bytes from its caller and knows nothing about where they came from."""
    harness_import_pattern = re.compile(r"^\s*(from|import)\s+tools\.harness\b", re.MULTILINE)
    offenders = [
        path
        for path, source in _guarded_module_sources().items()
        if harness_import_pattern.search(source)
    ]

    assert offenders == [], (
        f"found a `tools.harness` import in {offenders} -- the workbench must stay "
        "reference-neutral, persisting and orchestrating whatever reference material it is handed"
    )


def test_no_workbench_module_imports_the_reference_specific_test_scaffolding():
    """`_epb_selection.py`/`_epb_reference_input.py` are test-only EPB loaders. Importing one from
    production code would smuggle in exactly the reference knowledge this section forbids."""
    scaffolding_pattern = re.compile(r"_epb_(selection|reference_input)\b")
    offenders = [
        path
        for path, source in _guarded_module_sources().items()
        if scaffolding_pattern.search(source)
    ]

    assert offenders == []


def test_no_workbench_module_hard_codes_a_reference_id_or_directory_layout():
    """AST-level, not textual: the module docstrings *legitimately* discuss EPB (they explain why
    the code does not depend on it), so only string literals the code actually computes with are
    checked. `epb` is the real `reference_id` of the committed reference, and `canonical/`/`arch/`
    are its real directory layout -- a literal of either in executable code would be the workbench
    knowing which reference it was given."""
    offenders = {
        path: [
            literal
            for literal in _executable_string_literals(source)
            if any(
                token in literal.lower() for token in ("epb", "canonical/", "arch/", "reference/")
            )
        ]
        for path, source in _guarded_module_sources().items()
    }
    offenders = {path: literals for path, literals in offenders.items() if literals}

    assert offenders == {}, (
        f"found reference-specific string literal(s) in executable workbench code: {offenders!r}"
    )
    # Non-vacuous, like every other guard in this file: if `_executable_string_literals` ever
    # regressed to returning nothing -- a docstring-detection change, an AST API shift -- this
    # guard would pass silently forever while looking at nothing at all.
    literals = _executable_string_literals(
        _guarded_module_sources()["tools/assessment/workbench/lock.py"]
    )
    assert ".workspace.lock" in literals


def test_no_workbench_module_defines_an_epb_shaped_identifier():
    """The other half of the same guard: a hard-coded map does not have to hold an EPB *string* to
    be EPB-specific -- `_epb_finding_ids`, `EPB_LAYOUT` and friends are caught here."""
    sources = _guarded_module_sources()
    offenders = {
        path: sorted(name for name in _identifiers(source) if "epb" in name.lower())
        for path, source in sources.items()
    }
    offenders = {path: names for path, names in offenders.items() if names}

    assert offenders == {}
    # Non-vacuous: `_identifiers` really is walking the modules. `finding_draft_key` is the call
    # that makes the attribution derivation reference-neutral in the first place.
    assert "finding_draft_key" in _identifiers(
        sources["tools/assessment/workbench/plan_service.py"]
    )


def test_the_finding_attribution_derivation_contains_no_literal_id_map():
    """The specific defect an early draft of the plan would have introduced: reusing
    `test_assessment_package_builder_epb.py`'s `_finding_attribution_for`, whose entries are keyed
    by a hard-coded EPB `finding_id` map. Task 12 derived the attribution instead -- every key is
    `applicability.finding_draft_key(draft)`, computed from the draft itself -- so the function's
    body contains no dict literal with constant keys at all, and cannot be reference-specific.
    """
    tree = ast.parse(inspect.getsource(plan_service.derive_finding_attribution))
    literal_maps = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Dict)
        and any(isinstance(key, ast.Constant) and isinstance(key.value, str) for key in node.keys)
        # The one dict literal this function builds is the *entry* -- fixed field names, values
        # taken from the draft and the caller. A map keyed by finding ids is what is forbidden.
        and not {key.value for key in node.keys if isinstance(key, ast.Constant)}.issubset(
            {"finding_id", "detected_by", "detected_at", "evidence_refs"}
        )
    ]

    assert literal_maps == []
    assert "finding_draft_key" in inspect.getsource(plan_service.derive_finding_attribution)


def test_no_cli_verb_offers_a_way_to_name_resolver_code_to_load():
    """No caller-named code at the command-line surface, asserted across the whole tree at once
    rather than one group at a time: materialized-mode intake is what makes an ARXML-dependent
    profile reachable, so no `--arxml-resolver`-shaped option needs to exist anywhere."""
    options: set[str] = set()
    stack = [cli_main.build_parser()]
    while stack:
        for action in stack.pop()._actions:
            options.update(action.option_strings)
            if isinstance(action, argparse._SubParsersAction):
                stack.extend(action.choices.values())

    # Non-vacuous: the walk really did reach the leaf verbs, not just the root parser.
    assert {"--actor", "--confirm", "--source-docs-dir", "--detected-at"} <= options
    assert not [option for option in options if "resolver" in option or "arxml" in option]


# --------------------------------------------------------------------------
# "no e2e/UI suite applies" -- documented, not silently skipped. Same convention as
# test_m2c2_acceptance.py::test_no_e2e_test_module_exists_for_m2c2: this plan's Testing Strategy
# says "No e2e/UI tests apply" explicitly, and `test_workbench_epb.py` is an in-process end-to-end
# *integration* suite over the CLI's own entry point, not a UI/browser e2e suite.
# --------------------------------------------------------------------------


def test_no_e2e_test_module_exists_for_m2da():
    assessment_tests = ASSESSMENT_DIR / "tests"
    names = {p.name for p in assessment_tests.glob("test_*.py")}
    e2e_like = {name for name in names if "e2e" in name}

    assert e2e_like == set()
