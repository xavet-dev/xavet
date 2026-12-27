"""Shared wheel-build helper and expected-inventory constants for the packaging tests.

`test_packaging.py` (Part C, Task 2) and `test_m1_acceptance.py` (Part C, Task 4) both need to build
a real wheel of this project and assert the same exact schema/catalog/fixture inventory and the
same required-module presence set. This module is the single source of truth for both: the wheel
build subprocess call (with an explicit timeout, so a stalled `pip` cannot hang CI indefinitely) and
the expected-content literals. `conftest.py` wraps `build_wheel` in a session-scoped fixture so the
wheel they share is built once per test process (with `-n`, once per worker that needs it), not once
per consuming test module.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Iterable

#: Generous but bounded -- a real `pip wheel`/`pip install` normally completes in a few seconds
#: against an already-populated pip cache; this is a stall guard, not a performance budget.
WHEEL_BUILD_TIMEOUT_SECONDS = 300
WHEEL_INSTALL_TIMEOUT_SECONDS = 120

REPO_ROOT = Path(__file__).resolve().parents[3]

#: The console scripts this distribution installs, as an **exact** mapping.
#:
#: `xavet` is M2Da's CLI. Hard cutover (XAVET rename, decision D1): exactly this name, with no `a3se`
#: alias beside it. `xavet-service` is M2Db-1's stdio protocol server, registered in that plan's
#: **task 8** -- the task that adds it to `pyproject.toml` -- so that this expectation and the
#: `[project.scripts]` table it mirrors always move in the same commit. M2Db-1 task 1 deliberately
#: left this one exact while converting every other M2Da exact inventory into subset-plus-delta form:
#: a console script is a *command name in the user's PATH*, the one part of the distribution's
#: surface where "and whatever else showed up" is never an acceptable answer.
#:
#: Lives here rather than in `test_packaging.py` because two suites assert it from opposite ends and
#: must not disagree: `test_cli_main.py` reads `[project.scripts]` out of `pyproject.toml` (the
#: declaration), `test_packaging.py` parses `entry_points.txt` out of the built wheel (what actually
#: shipped). Two literals would let a half-applied rename pass both.
EXPECTED_CONSOLE_SCRIPTS = {
    "xavet": "tools.assessment.workbench.cli.main:main",
    "xavet-service": "tools.assessment.workbench.protocol.server:main",
}

#: Node/VS Code scaffolding, by exact filename and by suffix, plus the build artifact banned
#: everywhere.
#:
#: Lives here for the same reason `EXPECTED_CONSOLE_SCRIPTS` does: two acceptance suites assert this
#: from opposite ends -- M2Da's "no VS Code scaffolding anywhere", converted by M2Db-1 to "only under
#: `clients/vscode/`", and M2Db-2's "none of it entered the wheel" -- and two copies of the rule let
#: a stray file be a violation in one suite and clean in the other. It was exactly that: the suffix
#: set had `.ts` on one side and `.ts/.tsx/.js/.mjs/.cjs/.map` on the other, so a compiled `out/`
#: escaping the client directory was invisible to half the repository's guards.
NODE_SCAFFOLDING_NAMES = frozenset(
    {"package.json", "package-lock.json", "tsconfig.json", ".vscodeignore", ".mocharc.json"}
)

#: Every suffix a Node toolchain emits or consumes here: sources, the compiled output M2Db-2's
#: `tsc` produces, and the source maps beside it.
NODE_SCAFFOLDING_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".mjs", ".cjs", ".map"})

#: The one directory tracked Node scaffolding may live in.
VSCODE_CLIENT_PREFIX = "clients/vscode/"

#: The VS Code package format. M2Dc's, banned repo-wide until then and inside the client too.
VSIX_SUFFIX = ".vsix"


def node_artifact_violations(paths: Iterable[str]) -> dict[str, list[str]]:
    """Node scaffolding outside `clients/vscode/`, plus any `.vsix` artifact anywhere.

    Applied to `git ls-files` output it judges the repository; applied to a wheel's member list it
    judges the distribution, where *no* member is under `clients/vscode/` and every hit is therefore
    a violation -- which is the whole of "no Node artifact entered the wheel".

    Reports named buckets, empty ones dropped, so a failure says *which* way the guard was broken.
    """
    names = list(paths)
    misplaced = [
        name
        for name in names
        if (
            PurePosixPath(name).name in NODE_SCAFFOLDING_NAMES
            or PurePosixPath(name).suffix in NODE_SCAFFOLDING_SUFFIXES
        )
        and not name.startswith(VSCODE_CLIENT_PREFIX)
    ]
    vsix = [name for name in names if PurePosixPath(name).suffix == VSIX_SUFFIX]
    return {
        key: sorted(value)
        for key, value in (
            ("misplaced_node_scaffolding", misplaced),
            ("tracked_vsix_artifacts", vsix),
        )
        if value
    }


#: The protocol package's path inside the wheel (and inside the source tree), used to turn the
#: `EXPECTED_PROTOCOL_SCHEMAS`/`EXPECTED_PROTOCOL_FIXTURES` declarations below -- which are stated
#: relative to the package, mirroring how the assessment inventories are stated relative to
#: `tools/assessment/` -- into the member names a wheel is checked against.
PROTOCOL_PACKAGE_PATH = "tools/assessment/workbench/protocol"

#: Part A's seven object schemas + Part B's two = nine, per Parts A/B's plans and the Part C plan's
#: Context section ("Verified against Part A's and Part B's actual plan text"), plus M2b2's two
#: (`reference-input-payload.schema.json`, `reference-input-manifest.schema.json`) = eleven, plus
#: M2c2's one (`assessment-plan.schema.json`, the one frozen external artifact contract) = twelve,
#: plus M2Da's four workspace/audit/review/freeze schemas: `assessment-workspace.schema.json`
#: (Task 2), `audit-event.schema.json` and `freeze-record.schema.json` (Task 4 -- the freeze record
#: landed there rather than with `freeze_plan` because `repair_workspace` is its first consumer),
#: and `review-record.schema.json` (Task 14) = **sixteen**, M2Da's final count (Task 21).
EXPECTED_SCHEMA_FILES = {
    "assessment-plan.schema.json",
    "assessment-workspace.schema.json",
    "audit-event.schema.json",
    "evidence-reference.schema.json",
    "freeze-record.schema.json",
    "finding.schema.json",
    "gate-observation.schema.json",
    "operator-checkpoint.schema.json",
    "participant.schema.json",
    "reference-fact-manifest.schema.json",
    "reference-input-manifest.schema.json",
    "reference-input-payload.schema.json",
    "reference-project-contract.schema.json",
    "review-record.schema.json",
    "sut-profile.schema.json",
    "test-case.schema.json",
}

#: vocabulary, criteria, applicability-rules, gates (Parts A/B) + information-request (Part C's
#: Task 1) + applicability-matrix (M2a's Task 1) + reference-selection-rules (M2b1's Task 1) +
#: test-generation-rules (M2c1's Task 1) + finding-mapping (M3C's Task 3) = nine.
EXPECTED_CATALOG_FILES = {
    "applicability-matrix.yaml",
    "applicability-rules.yaml",
    "criteria.yaml",
    "finding-mapping.yaml",
    "gates.yaml",
    "information-request.yaml",
    "reference-selection-rules.yaml",
    "test-generation-rules.yaml",
    "vocabulary.yaml",
}

#: Five SUT-profile fixtures + four expected-applicability fixtures (Part A; Part B added none) +
#: four expected-scope fixtures (M2a's Task 5) + M2b2's eight reference-input fixtures (payload +
#: manifest per SUT profile, Task 4) = twenty-one, plus M2c2's four assessment-plan fixtures (one
#: per SUT profile, Task 12) = twenty-five.
EXPECTED_FIXTURE_FILES = {
    "fixtures/sut-profiles/architecture-only.yaml",
    "fixtures/sut-profiles/g0-chat-only.yaml",
    "fixtures/sut-profiles/incomplete-profile.yaml",
    "fixtures/sut-profiles/requirements-through-code.yaml",
    "fixtures/sut-profiles/unknown-value.yaml",
    "fixtures/expected-applicability/architecture-only.yaml",
    "fixtures/expected-applicability/g0-chat-only.yaml",
    "fixtures/expected-applicability/incomplete-profile.yaml",
    "fixtures/expected-applicability/requirements-through-code.yaml",
    "fixtures/expected-scope/architecture-only.yaml",
    "fixtures/expected-scope/g0-chat-only.yaml",
    "fixtures/expected-scope/incomplete-profile.yaml",
    "fixtures/expected-scope/requirements-through-code.yaml",
    "fixtures/reference-input/architecture-only.manifest.yaml",
    "fixtures/reference-input/architecture-only.payload.yaml",
    "fixtures/reference-input/g0-chat-only.manifest.yaml",
    "fixtures/reference-input/g0-chat-only.payload.yaml",
    "fixtures/reference-input/incomplete-profile.manifest.yaml",
    "fixtures/reference-input/incomplete-profile.payload.yaml",
    "fixtures/reference-input/requirements-through-code.manifest.yaml",
    "fixtures/reference-input/requirements-through-code.payload.yaml",
    "fixtures/assessment-plan/architecture-only.yaml",
    "fixtures/assessment-plan/g0-chat-only.yaml",
    "fixtures/assessment-plan/incomplete-profile.yaml",
    "fixtures/assessment-plan/requirements-through-code.yaml",
}

#: `packages`-governed modules that must be present in the wheel (subset/presence check, not an
#: exact match -- the wheel also legitimately contains `__init__.py` files, test modules under
#: `tools.assessment.tests`/`tools.harness.tests`, and `.dist-info/` metadata).
#:
#: M2c2 closed at fifteen; M2Da added fifteen more -- the nine application-service modules under
#: `tools/assessment/workbench/` (from its shared `errors.py` result/error DTOs in Task 1) plus the
#: six under `workbench/cli/` (from Task 16's `main.py`/`_output.py`, the task that also registered
#: the `tools.assessment.workbench.cli` package and the `xavet` console entry point in
#: `pyproject.toml`) = **thirty**, M2Da's final count (Task 21). `test_m2da_acceptance_inventory.py`
#: holds M2Da's own count and asserts this set matches the substantive modules actually on disk
#: under `workbench/`.
#:
#: M2Db-1 turned that exact count into "M2Da's thirty are still here, plus exactly
#: `EXPECTED_PROTOCOL_MODULES` and nothing else": every protocol module added by tasks 3-7 is
#: appended **here** *and* declared in the delta set below, in the same commit.
#:
#: M3B-1a applies the same rule a third time for `tools/assessment/arxml/`: every arxml module is
#: appended here *and* declared in `EXPECTED_ARXML_MODULES`, in the same commit. So the total is
#: M2Da's thirty plus exactly the two declared deltas -- asserted in
#: `test_m2da_acceptance_inventory.py`.
#:
#: M3B-2a applies it a fourth time for `tools/assessment/compare/`, the comparator core, through
#: `EXPECTED_COMPARE_MODULES`.
REQUIRED_MODULES = {
    "tools/assessment/_canonical_json.py",
    "tools/assessment/resolver.py",
    "tools/assessment/schema.py",
    "tools/assessment/catalog_loader.py",
    "tools/assessment/catalog/render.py",
    "tools/assessment/applicability.py",
    "tools/assessment/profile_invariants.py",
    "tools/assessment/review.py",
    "tools/assessment/gates.py",
    "tools/assessment/manifest_conformance.py",
    "tools/assessment/scope_resolver.py",
    "tools/assessment/reference_selector.py",
    "tools/assessment/reference_input_builder.py",
    "tools/assessment/assessment_planner.py",
    "tools/assessment/assessment_package_builder.py",
    "tools/assessment/workbench/errors.py",
    "tools/assessment/workbench/layout.py",
    "tools/assessment/workbench/assessment_session.py",
    "tools/assessment/workbench/session_manifest.py",
    "tools/assessment/workbench/session_commit.py",
    "tools/assessment/workbench/bound_plan.py",
    "tools/assessment/workbench/participant_register.py",
    "tools/assessment/workbench/session_declarations.py",
    "tools/assessment/workbench/session_comparisons.py",
    "tools/assessment/workbench/published_report.py",
    "tools/assessment/workbench/session_service.py",
    "tools/assessment/workbench/participant_service.py",
    "tools/assessment/workbench/declaration_service.py",
    "tools/assessment/workbench/session_diagnostics.py",
    "tools/assessment/workbench/session_inspection.py",
    "tools/assessment/workbench/session_close_checks.py",
    "tools/assessment/workbench/session_close_service.py",
    "tools/assessment/workbench/session_view_service.py",
    "tools/assessment/workbench/session_repair_service.py",
    "tools/assessment/workbench/cli/session_commands.py",
    "tools/assessment/workbench/cli/_session_options.py",
    "tools/assessment/workbench/cli/session_setup_commands.py",
    "tools/assessment/workbench/cli/session_trial_commands.py",
    "tools/assessment/workbench/cli/session_evidence_commands.py",
    "tools/assessment/workbench/cli/session_input_checkpoint_commands.py",
    "tools/assessment/workbench/cli/session_outcome_commands.py",
    "tools/assessment/workbench/cli/session_report_commands.py",
    "tools/assessment/workbench/cli/session_lifecycle_commands.py",
    # M3A-2a task 8: the trial-execution record's own services. A module of its own rather than more
    # of `session_service.py`, which governs a different lifecycle -- that one takes a session from
    # `new` to `open`, this one records what an open session does -- and the split is what lets
    # `session show` report trials without either module importing the other in a circle.
    "tools/assessment/workbench/trial_service.py",
    # Cleanup 4b: the readers of that record and its summary, split from `trial_service`.
    "tools/assessment/workbench/trial_records.py",
    # M3A-2a task 10: evidence intake, the third session lifecycle. Beside `trial_service.py` and
    # not inside it: one records what the operator *did* and the other what the session *holds*,
    # and the evidence store is read by `session show`, `session validate` and `evidence-show`
    # without any of them going through a trial.
    "tools/assessment/workbench/evidence_service.py",
    # M3A-2b task 8: the checkpoints, the fourth session lifecycle. Beside the three above and not
    # inside any of them: `trial_service` records what the operator *did* and `evidence_service` what
    # the session *holds*, while this one records what any of it **means** -- the manifest-backed
    # input checkpoint first, then the operator result, the recorded conflict resolution and the
    # G0-G5 execution records. Neither of them imports it, which is what keeps `evidence_service`
    # able to existence-check a checkpoint reference without a cycle.
    "tools/assessment/workbench/checkpoint_service.py",
    # Cleanup 3b: what was split from it -- the readers of its four record kinds, the rules for what
    # a recorded outcome may say, a service each for the input checkpoint, the resolution and the
    # gate record, and the read view over all of them. `checkpoint_service` keeps the operator
    # result.
    "tools/assessment/workbench/checkpoint_records.py",
    "tools/assessment/workbench/checkpoint_rules.py",
    "tools/assessment/workbench/input_checkpoint_service.py",
    "tools/assessment/workbench/resolution_service.py",
    "tools/assessment/workbench/gate_service.py",
    "tools/assessment/workbench/checkpoint_view_service.py",
    # M3C task 6: the architecture oracle run inside a session. It imports `evidence_service` and
    # `trial_service`, and no service imports it.
    "tools/assessment/workbench/comparison_service.py",
    # M3C task 12: the report's read side, below both the service that publishes it and the one that
    # adopts an interrupted publication.
    "tools/assessment/workbench/report_assembly.py",
    # M3C task 11: the assessment report, rendered from every other service's reads and published
    # once. No service imports it.
    "tools/assessment/workbench/report_service.py",
    "tools/assessment/workbench/workspace.py",
    # Cleanup 4b: what was split from it -- what a published `frozen/` bundle is, and the repair.
    # `workspace` keeps the diagnosis.
    "tools/assessment/workbench/frozen_bundle.py",
    "tools/assessment/workbench/workspace_repair.py",
    "tools/assessment/workbench/storage.py",
    "tools/assessment/workbench/audit.py",
    "tools/assessment/workbench/commit.py",
    "tools/assessment/workbench/lock.py",
    "tools/assessment/workbench/intake_service.py",
    "tools/assessment/workbench/scope_service.py",
    "tools/assessment/workbench/plan_service.py",
    # Cleanup 4b: freezing the reviewed plan, split from `plan_service`.
    "tools/assessment/workbench/plan_freeze_service.py",
    "tools/assessment/workbench/cli/main.py",
    "tools/assessment/workbench/cli/_output.py",
    "tools/assessment/workbench/cli/workspace_commands.py",
    "tools/assessment/workbench/cli/intake_commands.py",
    "tools/assessment/workbench/cli/scope_commands.py",
    "tools/assessment/workbench/cli/plan_commands.py",
    # M2Db-1 task 3: the NDJSON framing codec, the first substantive protocol module.
    "tools/assessment/workbench/protocol/framing.py",
    # M2Db-1 task 5: the handshake, the version check and the session state machine.
    "tools/assessment/workbench/protocol/session.py",
    # M2Db-1 task 6: the method registry and the dispatch onto the M2Da services.
    "tools/assessment/workbench/protocol/dispatch.py",
    # M2Db-1 task 7: the sequential server loop and the process lifecycle.
    "tools/assessment/workbench/protocol/server.py",
    # M3B-1a task 2: the hardened loader for input this project did not write.
    "tools/assessment/arxml/loading.py",
    # M3B-1a task 3: trusted schema resolution and the import closure.
    "tools/assessment/arxml/schema_source.py",
    # M3B-1a task 4: the three-valued outcome and the XAVET-vocabulary violations.
    "tools/assessment/arxml/schema_validation.py",
    # M3B-1a task 5: the aggregate record one run produces, and the byte-stable writer CI polices.
    "tools/assessment/arxml/record.py",
    # M3B-1b task 2: what an entity is, and the counting identities that say nothing was lost.
    "tools/assessment/arxml/entities.py",
    # M3B-1b task 3: canonical identity, structural addressing, whitespace and the projection.
    "tools/assessment/arxml/canonical.py",
    # M3B-1b task 4: the reader itself -- one foreign ARXML into the normalized graph, with no
    # default path, no reference knowledge and no provenance stamp.
    "tools/assessment/arxml/candidate.py",
    # M3B-1a task 6: the `xavet arxml validate` command surface. It sits beside the other command
    # modules because it *is* one, and is declared in `EXPECTED_ARXML_CLI_MODULES` rather than in
    # `EXPECTED_ARXML_MODULES` because the latter is checked against the wheel's `arxml/` members.
    # The group's entry module, its issue codes and one module per verb.
    "tools/assessment/workbench/cli/arxml_commands.py",
    "tools/assessment/workbench/cli/_arxml_issues.py",
    "tools/assessment/workbench/cli/arxml_validate_commands.py",
    "tools/assessment/workbench/cli/arxml_read_commands.py",
    "tools/assessment/workbench/cli/arxml_compare_commands.py",
    # M3B-2a task 2: the authored identity map, loaded into the lookup a comparison uses in both
    # directions -- and the two checks the committed schema cannot make, one a refusal and one a
    # reported condition.
    "tools/assessment/compare/identity.py",
    # M3B-2a task 3: the scope-selected expected projection -- M3B-1b's reader run over the
    # reference's own documents, merged, joined to the fact manifest by the
    # `(collection, source document, short name)` triple, and narrowed to the facts the declared
    # capability compares. The reference-specific half of that join arrives as data.
    "tools/assessment/compare/expected.py",
    # M3B-2a task 4: the pure difference -- what the two sides disagree about, with every
    # reference-bearing field translated into `canonical_id` space first so that a matched pair
    # whose keys differ only by identifier space does not report a mismatch. No clock, no
    # filesystem, no policy, and no severity anywhere in the value it returns.
    "tools/assessment/compare/diff.py",
    # M3B-2a task 5: candidate-side consistency -- the conditions no expected side can show. A
    # `*_key` naming a key the document defines nowhere is a defect of that document alone, so it is
    # read from the candidate projection by itself; the one condition here that consults the map,
    # `identity-collision`, is still a statement about the document rather than about the map.
    "tools/assessment/compare/consistency.py",
    # M3B-2a task 6: the judgement -- the only module in the package that consults a policy. Five
    # separate inputs so that their independence is demonstrable rather than asserted, unattributed
    # `FindingDraft`s out (the CLI stamps the id and the clock), and a kind vocabulary closed in
    # three places that a test holds to being one: this module's own, the catalog's
    # `architecture_finding_kind`, and what it actually emits.
    "tools/assessment/compare/oracle.py",
    # M3B-2a task 7: the edge of one comparison -- the only module in the package that opens a file
    # it was not handed or asks what time it is. It reads the five inputs `xavet arxml compare` is
    # pointed at, refuses a comparison whose candidate provenance the schema-validation record does
    # not establish, runs the core over them, and stamps the drafts with an injected clock and a
    # content-derived id. It sits here rather than in the command module for the reason `validate`
    # calls one function and `read` calls one function: a command surface names documents and maps a
    # refusal onto an exit code, it does not hold a pipeline.
    "tools/assessment/compare/comparison.py",
    # M3B-2a review phase: the one way this package reads a YAML input somebody else may have
    # written. Four readers each spelled the sequence themselves and drifted on all three of the
    # things a reader can drift on -- the byte bound, the `RecursionError` catch, and whether a
    # refusal quotes the `reason` an operator matches on -- so the sequence is written once and the
    # callers supply only their own exception class, reasons and label.
    "tools/assessment/compare/reading.py",
    # M3B-1a review phase: the atomic-write protocol `workbench/storage.py` established and
    # `arxml/record.py` needs, as one leaf helper both import. Top level, so it is declared in
    # `EXPECTED_ARXML_SHARED_MODULES` -- neither of the package-scoped sets could hold it.
    "tools/assessment/_atomic_write.py",
    # The path questions `pathlib` answers differently from Python 3.13 and 3.14 on, as one leaf
    # helper `arxml/`, `compare/` and `workbench/` import. Declared beside `_atomic_write.py`.
    "tools/assessment/_filesystem.py",
    # The YAML loader for documents from outside, imported by the same three packages.
    "tools/assessment/_yaml_loading.py",
    # M3A-2a task 5: the evidence admissibility and precedence rules, pure, beside `review.py` and
    # `gates.py` and for the same reason -- a rule table with no I/O and no service import, so the
    # facts it needs that it cannot reach (whether the stored bytes still verify, whether a
    # collector is a registered participant) arrive as parameters rather than as an import. Top
    # level, so it is declared in `EXPECTED_ADMISSIBILITY_MODULES`: `EXPECTED_SESSION_MODULES`'
    # members must be `workbench/` sources, since the guard-coverage scan that reads that set scans
    # `workbench/` only.
    "tools/assessment/admissibility.py",
    # M3A-2b task 5: the manifest-backed input checkpoint's completeness rules -- what the bound
    # `reference_input_manifest` obliges the operator to answer, which of those facts are still
    # unanswered, what is wrong with one answer, and the two statements
    # `docs/assessment-methodology.md` derives from the observed states. Pure for
    # `admissibility.py`'s reason and stored for nobody's: the record has no property a derived
    # consequence could be written to, so a later rule change cannot be silently contradicted by a
    # field. Top level, so `EXPECTED_ADMISSIBILITY_MODULES` again -- the same argument that set was
    # created for, and the reason it is named for the *shape* of module rather than for M3A-2a.
    "tools/assessment/input_checkpoint.py",
    # M3C task 4: which criteria and gates a comparison's findings bear on, pure and derived on
    # every read for `admissibility.py`'s reason. Top level, so `EXPECTED_ADMISSIBILITY_MODULES`.
    "tools/assessment/finding_mapping.py",
    # M3C task 8: the verdict, gate and envelope rules, pure and stored nowhere, on that footing.
    "tools/assessment/verdicts.py",
    # M3C task 10: the report document and its Markdown rendering, pure on the same footing.
    "tools/assessment/report.py",
    # Cleanup 4a: the integrity checks split from `assessment_package_builder.py`. Top level, so the
    # same set. Unlike its neighbours there it reads the catalogs, through `catalog_loader`.
    "tools/assessment/assessment_plan_integrity.py",
}

# --------------------------------------------------------------------------
# M2Db-1 protocol delta sets.
#
# M2Da pinned exact counts and exact sets so scope creep could not land quietly. Those pins are
# correct for M2Da and wrong as permanent fixtures: M2Db-1 legitimately adds modules, schemas,
# fixtures, import roots and a console script. Task 1 converted each exact pin into "M2Da's set is
# still fully present" **plus** an exact delta -- strictly harder to satisfy by accident than
# deleting the assertion would be.
#
# Every set below is created **empty** and grows in the *same task and the same commit* that adds
# the file it names ("Staged expectations, not deferred ones"). Filling one ahead of the code leaves
# the tree red; filling it afterwards would let the addition land unreviewed.
#
# They are kept deliberately **separate** from the assessment inventories above: the protocol is a
# normative *interface* contract, never a normative *assessment* artifact. It never enters a frozen
# assessment bundle, never participates in its hashes, and its schemas live under their own `$id`
# namespace outside the offline schema registry. Merging either pair of sets would quietly undo that.
# --------------------------------------------------------------------------

#: Substantive protocol modules, repo-relative, in the same shape as `REQUIRED_MODULES`. **Never**
#: an `__init__.py`: `test_every_workbench_module_on_disk_is_declared_in_the_packaging_inventory`
#: filters package markers out of its on-disk scan, so a marker declared here would make that guard
#: unsatisfiable. Markers go in `EXPECTED_PROTOCOL_PACKAGE_MARKERS` instead. Grown by tasks 3-7.
#:
#: Task 3 declared `framing.py`: the NDJSON codec, the byte contract both languages implement
#: against the same fixtures. Task 5 declared `session.py`: the handshake, the version check and the
#: session state machine -- six of the ten transport error codes. Task 6 declared `dispatch.py`: the
#: method registry and the dispatch onto the M2Da services -- the remaining three codes, and the one
#: place a method name is matched. Task 7 declared `server.py`: the sequential loop and the process
#: lifecycle -- stdout purity, EOF shutdown and signal handling. It produces no error code of its
#: own, which is what keeps the ten transport codes a closed set no loop can quietly extend.
EXPECTED_PROTOCOL_MODULES = {
    "tools/assessment/workbench/protocol/framing.py",
    "tools/assessment/workbench/protocol/session.py",
    "tools/assessment/workbench/protocol/dispatch.py",
    "tools/assessment/workbench/protocol/server.py",
}

#: The protocol package's `__init__.py` markers, and nothing else. Used **only** by
#: `test_the_guard_actually_covers_every_workbench_module`, whose scan (`_module_sources()`)
#: deliberately *includes* markers -- the reference-neutrality guards must read every file. The two
#: sets exist because the two guards disagree about markers on purpose; one shared set would break
#: whichever guard it was not shaped for. Grown by task 2.
EXPECTED_PROTOCOL_PACKAGE_MARKERS = {
    "tools/assessment/workbench/protocol/__init__.py",
}

#: Protocol schema **filenames** (bare, as in `EXPECTED_SCHEMA_FILES`), living under
#: `tools/assessment/workbench/protocol/schemas/`. Kept out of `EXPECTED_SCHEMA_FILES`, which stays
#: at sixteen: that inventory governs `tools/assessment/schemas/`, the assessment-document registry.
#: Grown by task 2.
#:
#: Task 2 declared **seventeen**: five `protocol-*` documents (the request and response envelopes,
#: the transport error object, the handshake result, and the shared service-result shape) plus one
#: params and one result document for each of the six v1.0 methods. The per-method documents are
#: separate files even where their content coincides, because that is exactly what makes
#: extensibility rule 6 -- "adding a method creates new files and modifies none of the existing
#: ones" -- achievable: a single shared "method schema" would have to be edited for the seventh
#: method, and a single tightened `data` shape would drag every other method's contract with it.
EXPECTED_PROTOCOL_SCHEMAS = {
    "method-intake-show-params.schema.json",
    "method-intake-show-result.schema.json",
    "method-plan-show-params.schema.json",
    "method-plan-show-result.schema.json",
    "method-scope-show-params.schema.json",
    "method-scope-show-result.schema.json",
    "method-session-initialize-params.schema.json",
    "method-session-initialize-result.schema.json",
    "method-workspace-show-params.schema.json",
    "method-workspace-show-result.schema.json",
    "method-workspace-validate-params.schema.json",
    "method-workspace-validate-result.schema.json",
    "protocol-envelope-request.schema.json",
    "protocol-envelope-response.schema.json",
    "protocol-error.schema.json",
    "protocol-handshake-result.schema.json",
    "protocol-service-result.schema.json",
}

#: Protocol conformance fixtures, as paths **relative to
#: `tools/assessment/workbench/protocol/`** (e.g. `fixtures/framing/accept/handshake.bin`), mirroring
#: how `EXPECTED_FIXTURE_FILES` is relative to `tools/assessment/`. Kept out of
#: `EXPECTED_FIXTURE_FILES`, which stays at twenty-five. Grown by tasks 2-3.
#:
#: Task 2 declared the **schema** set: one well-formed document per schema under
#: `fixtures/schema/valid/`, and at least one targeted violation per schema under
#: `fixtures/schema/invalid/`, named `<schema stem>--<reason>.json` and asserted to fail *for that
#: reason* (`test_protocol_contract.py`). The three **framing** fixture categories
#: (`accept`, `reject`, `eof-tail`) are raw bytes rather than JSON documents and arrive in task 3.
#:
#: Task 3 declared those three, twenty-four files in all. They are `.bin` rather than `.json`
#: because several of them are deliberately **not** decodable -- a byte-order mark, a truncated
#: UTF-8 sequence, a `NaN` token, an unterminated tail -- and a `.json` extension would invite an
#: editor, a linter or a future glob to "fix" exactly the property being tested. The three
#: categories are separate directories, not one, because the contract distinguishes three outcomes:
#: a frame, a *specifically* classified refusal, and silence (`docs/assessor-workbench-protocol.md`
#: section 1.1). The oversized-frame case has no fixture on purpose -- a >16 MiB file would be paid
#: for by every clone forever, to test a length comparison -- and is generated in the test instead.
EXPECTED_PROTOCOL_FIXTURES = {
    "fixtures/framing/accept/error-response-uncorrelated.bin",
    "fixtures/framing/accept/error-response.bin",
    "fixtures/framing/accept/escaped-control-characters.bin",
    "fixtures/framing/accept/handshake-request.bin",
    "fixtures/framing/accept/handshake-response.bin",
    "fixtures/framing/accept/non-ascii-strings.bin",
    "fixtures/framing/accept/service-request.bin",
    "fixtures/framing/accept/service-response-failed-result.bin",
    "fixtures/framing/accept/service-response-ok.bin",
    "fixtures/framing/accept/several-frames-in-one-read.bin",
    "fixtures/framing/eof-tail/complete-object-without-trailing-lf.bin",
    "fixtures/framing/eof-tail/frame-then-unterminated-tail.bin",
    "fixtures/framing/eof-tail/truncated-object-without-trailing-lf.bin",
    "fixtures/framing/reject/byte-order-mark--utf8-bom-before-the-object.bin",
    "fixtures/framing/reject/empty-line--no-bytes-before-lf.bin",
    "fixtures/framing/reject/invalid-utf8--truncated-multibyte-sequence.bin",
    "fixtures/framing/reject/malformed-json--trailing-comma.bin",
    "fixtures/framing/reject/malformed-json--unterminated-object.bin",
    "fixtures/framing/reject/non-finite-number--infinity.bin",
    "fixtures/framing/reject/non-finite-number--nan.bin",
    "fixtures/framing/reject/not-an-object--array.bin",
    "fixtures/framing/reject/not-an-object--null-scalar.bin",
    "fixtures/framing/reject/not-an-object--number-scalar.bin",
    "fixtures/framing/reject/not-an-object--string-scalar.bin",
    "fixtures/schema/invalid/method-intake-show-params--unknown-key.json",
    "fixtures/schema/invalid/method-intake-show-result--missing-data.json",
    "fixtures/schema/invalid/method-plan-show-params--root-not-a-string.json",
    "fixtures/schema/invalid/method-plan-show-result--missing-issues.json",
    "fixtures/schema/invalid/method-scope-show-params--root-empty-string.json",
    "fixtures/schema/invalid/method-scope-show-result--issue-location-wrong-type.json",
    "fixtures/schema/invalid/method-session-initialize-params--missing-client-version.json",
    "fixtures/schema/invalid/method-session-initialize-result--missing-methods.json",
    "fixtures/schema/invalid/method-workspace-show-params--missing-root.json",
    "fixtures/schema/invalid/method-workspace-show-result--ok-not-boolean.json",
    "fixtures/schema/invalid/method-workspace-validate-params--root-wrong-type.json",
    "fixtures/schema/invalid/method-workspace-validate-result--issues-not-an-array.json",
    "fixtures/schema/invalid/protocol-envelope-request--id-not-a-string.json",
    "fixtures/schema/invalid/protocol-envelope-request--missing-protocol.json",
    "fixtures/schema/invalid/protocol-envelope-response--id-missing.json",
    "fixtures/schema/invalid/protocol-envelope-response--result-and-error-both-present.json",
    "fixtures/schema/invalid/protocol-error--unknown-code.json",
    "fixtures/schema/invalid/protocol-handshake-result--methods-entry-not-a-string.json",
    "fixtures/schema/invalid/protocol-service-result--issue-missing-code.json",
    "fixtures/schema/valid/method-intake-show-params.json",
    "fixtures/schema/valid/method-intake-show-result.json",
    "fixtures/schema/valid/method-plan-show-params.json",
    "fixtures/schema/valid/method-plan-show-result.json",
    "fixtures/schema/valid/method-scope-show-params.json",
    "fixtures/schema/valid/method-scope-show-result.json",
    "fixtures/schema/valid/method-session-initialize-params.json",
    "fixtures/schema/valid/method-session-initialize-result.json",
    "fixtures/schema/valid/method-workspace-show-params.json",
    "fixtures/schema/valid/method-workspace-show-result.json",
    "fixtures/schema/valid/method-workspace-validate-params.json",
    "fixtures/schema/valid/method-workspace-validate-result.json",
    "fixtures/schema/valid/protocol-envelope-request.json",
    "fixtures/schema/valid/protocol-envelope-response.json",
    "fixtures/schema/valid/protocol-error.json",
    "fixtures/schema/valid/protocol-handshake-result.json",
    "fixtures/schema/valid/protocol-service-result.json",
}


# --------------------------------------------------------------------------
# M3B-1a arxml delta sets.
#
# The same conversion M2Db-1 Task 1 performed for the protocol package, applied a third time for
# `tools/assessment/arxml/` -- the official-schema validator. Every set below is created **empty**
# and grows in the same task and the same commit that adds the file it names; a set filled ahead of
# its code leaves the tree red on `declared_but_absent_*`, and one filled afterwards would let the
# addition land unreviewed.
#
# Kept **separate** from both the assessment inventories above and the protocol delta sets, for two
# different reasons. Separate from the protocol sets because they are unrelated surfaces that must be
# able to move independently. Separate from `EXPECTED_SCHEMA_FILES` (16) and `EXPECTED_FIXTURE_FILES`
# (25) because those two are M2Da-era exact pins that six milestone acceptance suites assert counts
# against: the arxml schemas and fixtures share their *directories* (unlike the protocol's, which
# have their own package), so the only way to keep those pins meaningful is to declare the arxml
# additions beside them rather than inside them.
# --------------------------------------------------------------------------

#: The arxml package's path inside the wheel (and inside the source tree).
ARXML_PACKAGE_PATH = "tools/assessment/arxml"

#: Substantive arxml modules, repo-relative, in the same shape as `REQUIRED_MODULES`. **Never** an
#: `__init__.py`, for the same reason `EXPECTED_PROTOCOL_MODULES` never holds one: the packaging
#: inventory guard filters package markers out of its on-disk scan, so a marker declared here would
#: make that guard unsatisfiable. Markers go in `EXPECTED_ARXML_PACKAGE_MARKERS` instead.
#:
#: Grown by tasks 2-5: `loading.py` (task 2), `schema_source.py` (task 3), `schema_validation.py`
#: (task 4), `record.py` (task 5). Task 6's CLI module lands under `workbench/cli/` and is declared
#: in `EXPECTED_ARXML_CLI_MODULES` below -- it is a command surface, not part of the validator, and
#: `test_packaging.py` checks *this* set against the wheel's `tools/assessment/arxml/` members, so a
#: module living elsewhere could never satisfy it.
#:
#: Task 2 declared `loading.py`: the hardened reader, and the first module of the package. It is the
#: boundary the untrusted-input limits live at -- byte, depth, element, entity and external-reference
#: -- because `xavet arxml validate` can be pointed at a file the assessed party supplied, and the
#: validator that reads it next parses with a stack that defends against none of them.
#:
#: Task 3 declared `schema_source.py`: the schema as a *source* rather than a path -- trusted
#: configuration only, entry/release/source label declared rather than inferred, and digests over the
#: whole resolved import closure keyed by paths relative to the schema directory. It imports no
#: validator: the closure is walked here, through `loading.py`, so the digests the record pins are
#: computed identically whether or not the `xsd` extra is installed.
#: Task 4 declared `schema_validation.py`: the validation *policy* -- the three-valued outcome, the
#: four blocked reasons, and the translation of a validator's violations into this project's own
#: closed vocabulary at the boundary, so no validator text ever reaches a finding. It is the first
#: and only module that imports the optional `xsd` extra, and it does so inside the factory that
#: needs it: `tools.assessment.arxml` must stay importable where the extra is absent, which is
#: exactly where the `blocked` path has to stay honest.
#:
#: Task 5 declared `record.py`: the aggregate one run produces -- one shared schema block, one
#: outcome per document, keyed by repository-relative path -- plus the byte-stable writer and the
#: validating reader. It is the only module here that *persists* anything, and the digests it
#: commits are what let CI police a check it can never perform: no schema is ever in the repository,
#: so CI cannot validate, but it can compare a file against the hash the record claims was
#: validated.
#: M3B-1b task 2 declared `entities.py`: what an *entity* is -- an element in a recognized AUTOSAR
#: namespace carrying its **own** `SHORT-NAME` -- and the counting identities that make "nothing was
#: lost while reading" checkable. It is the first module of the second part of M3B and it deliberately
#: builds nothing: keys and record shapes are task 3's, the reader that assembles them is task 4's,
#: and what lives here is the classification both rest on, because a wrong answer to it is silent
#: everywhere else. It also carries the refusal M3B-1a had no reason for -- a root element correctly
#: named `AUTOSAR` in a namespace nobody recognizes -- as a `LoadError` subclass with a reason of its
#: own, so `loading.py`'s closed set of nine stays exactly as that plan pinned it.
#:
#: M3B-1b task 3 declared `canonical.py`: the three identifiers and the rules that compute them --
#: `key` as the `SHORT-NAME` chain (entities only, no positional index), `path` and `location` as the
#: loader recorded them, whitespace normalized once with `xml:space` honoured, and a `*-REF` read as
#: the key it names whether or not that key exists. It also owns the two decisions a graph cannot be
#: trusted without: a colliding key puts **none** of its occurrences in `entities` and all of them,
#: complete and individually tagged, in `duplicate_entities`; and `semantic_projection()` is the pure
#: function that drops every provenance field, since `content_hash`, `path` and `location` describe
#: bytes and *must* change when a document is reordered. It still builds no graph -- which collection
#: an element belongs to is task 4's -- and it names no reference document, asserted by a source scan.
#:
#: Task 4 declared `candidate.py`: the reader itself, and the one module here a caller points at a
#: file. It decides which collection an element belongs to and what its record holds, and it decides
#: it from AUTOSAR's own naming convention rather than from a closed list of names -- a closed list
#: would make a component type this reader has never met stop being a component, which is the one
#: mistake a comparison cannot survive, where the suffix rule's opposite mistake costs nothing
#: because `kind` carries the document's own word. Everything it cannot model it records: an entity
#: with no record shape becomes an `unknown_entity` keyed by its canonical key, and a structural node
#: is counted in the namespace-qualified histogram instead. It has **no default path, no environment
#: variable and no knowledge of the EPB reference** -- asserted by a source scan for `reference/`,
#: `.arxml` and `Epb`, by a scan for a module-level path constant, and by a scan proving it imports
#: no part of `tools.harness`, whose `CanonicalGraph` stamps every element `extracted` or `authored`
#: and is exactly the claim a candidate reader may not inherit. Every document reaches it through
#: `entities.load_candidate_document`, so M3B-1a's untrusted-input limits defend a read exactly as
#: they defend a validation; `test_arxml_candidate.py` proves that by pointing this reader at every
#: hostile fixture and importing M3B-1a's own refusal table to say what each must be refused for.
EXPECTED_ARXML_MODULES = {
    "tools/assessment/arxml/loading.py",
    "tools/assessment/arxml/schema_source.py",
    "tools/assessment/arxml/schema_validation.py",
    "tools/assessment/arxml/record.py",
    "tools/assessment/arxml/entities.py",
    "tools/assessment/arxml/canonical.py",
    "tools/assessment/arxml/candidate.py",
}

#: The command modules M3B-1a adds **under `workbench/cli/`**, repo-relative. A third arxml delta
#: set rather than an entry in the two above, because each of them is checked against a different
#: thing: `EXPECTED_ARXML_MODULES` against the wheel's `tools/assessment/arxml/` members (a command
#: module is not one), and `EXPECTED_ARXML_PACKAGE_MARKERS` against `__init__.py` files. What this
#: one feeds is the pair of guards that judge `workbench/`: the coverage scan in
#: `test_m2da_acceptance.py`, which must account for every `.py` file under it, and the packaging
#: inventory, whose M2Da baseline is "M2Da's fifteen plus exactly the declared deltas".
#:
#: Task 6 declared `arxml_commands.py`: the `xavet arxml validate` verb -- the flag set task 7's one
#: manual invocation is written against, the exit-code mapping (`valid` 0, anything else 1, an
#: undeclared release beside a configured schema directory 2), and the record `--out-record` writes.
#: It takes nothing from a workspace, which is the property that keeps the schema the assessed party
#: cannot choose.
#:
#: Cleanup 2 split that module by verb: `arxml_commands.py` registers the three verb modules, and
#: the verb described above is in `arxml_validate_commands.py`. The command-surface scans read
#: exactly this set, through `_arxml_doubles.command_module_sources()`.
EXPECTED_ARXML_CLI_MODULES = {
    "tools/assessment/workbench/cli/arxml_commands.py",
    "tools/assessment/workbench/cli/_arxml_issues.py",
    "tools/assessment/workbench/cli/arxml_validate_commands.py",
    "tools/assessment/workbench/cli/arxml_read_commands.py",
    "tools/assessment/workbench/cli/arxml_compare_commands.py",
}

#: Leaf helpers M3B-1a adds at the **top level** of `tools/assessment/`, repo-relative. A fourth
#: delta set for the same reason the third one exists: each set is checked against a different
#: thing, and a module at the top level is under neither `arxml/` nor `workbench/`, so neither of
#: those guards could ever account for it. Declared here so `REQUIRED_MODULES` stays "M2Da's thirty
#: plus exactly the declared deltas" and a helper cannot reach the wheel inventory undeclared.
#:
#: The review phase declared `_atomic_write.py`: the same-directory temp file, `flush`/`fsync` and
#: `os.replace` that make a write all-or-nothing, extracted from the second copy of it that shipped
#: in `arxml/record.py`. `workbench/storage.py` established the protocol and `record.py` needs the
#: identical guarantees for the artifact it commits, so it is a leaf helper both import -- exactly
#: what `_canonical_json.py` already is for the digest both sides of that boundary need. Importing
#: `storage` would have inverted the `cli -> arxml` dependency; importing a helper that depends on
#: neither inverts nothing.
#:
#: `_filesystem.py` is the second one: whether a path exists, what it is and where it leads,
#: answered alike on every supported Python. `record.py` and `schema_source.py` need it, and so does
#: every `workbench/` module that asks about a path an assessor typed or a manifest holds.
#: `_yaml_loading.py` is the third: `record.py` reads a committed record with it.
EXPECTED_ARXML_SHARED_MODULES = {
    "tools/assessment/_atomic_write.py",
    "tools/assessment/_filesystem.py",
    "tools/assessment/_yaml_loading.py",
}

#: The arxml package's `__init__.py` markers, and nothing else -- the counterpart of
#: `EXPECTED_PROTOCOL_PACKAGE_MARKERS`, existing for the same reason: the packaging-inventory guard
#: and the guard-coverage scan disagree about markers on purpose, and one shared set would break
#: whichever guard it was not shaped for. Grown by task 2.
EXPECTED_ARXML_PACKAGE_MARKERS = {
    "tools/assessment/arxml/__init__.py",
}

#: Arxml schema **filenames** (bare, as in `EXPECTED_SCHEMA_FILES`). Unlike the protocol's, these
#: live in `tools/assessment/schemas/` -- they *are* assessment documents, registered in the offline
#: schema registry under the assessment `$id` namespace -- so this set is a declared delta over
#: `EXPECTED_SCHEMA_FILES` rather than an inventory of a separate directory. Grown by tasks 4-5:
#: `arxml-schema-validation.schema.json` (one document's outcome) and
#: `arxml-schema-validation-record.schema.json` (the aggregate).
#: Task 4 declared `arxml-schema-validation.schema.json`: **one document's** outcome. The aggregate a
#: run produces is a different object and gets its own schema in task 5 -- validating an aggregate
#: against this one simply fails, which is why the two are defined separately rather than as one
#: document with optional halves.
#: Task 5 declared `arxml-schema-validation-record.schema.json`: **the aggregate**, with `documents`
#: keyed by repository-relative path so that uniqueness is structural rather than an invariant
#: `uniqueItems` cannot express. It references task 4's `$defs` rather than restating them, so the
#: two schemas cannot drift into two spellings of one violation vocabulary while remaining two
#: documents -- which they must, since an aggregate simply fails against the single-document schema.
#:
#: M3B-1b task 1 declared the pair that is the interface between reading an ARXML and comparing it:
#: `normalized-architecture-graph.schema.json` (one candidate document read into a shape a
#: comparison can consume -- keyed collections, `key`/`path`/`location`, `unknown_entities`,
#: `duplicate_entities`, `unmodelled_nodes`) and `normalized-architecture-projection.schema.json`
#: (the same model with every provenance field dropped). Two documents rather than one with optional
#: halves, for the reason the two above are two: `content_hash`, `path` and `location` *must* change
#: when a document is reordered, so order- and prefix-invariance can only be asserted over the
#: projection, and a projection quietly carrying a `path` has to *fail* rather than validate. The
#: projection `$ref`s every record shape out of the graph, so the two cannot drift into two
#: spellings of one model. Both are declared here rather than in `EXPECTED_SCHEMA_FILES` for the
#: reason the arxml delta exists at all: that literal's count is a claim six milestone suites assert
#: against.
#: M3B-2a's task 1 adds `architecture-identity-map.schema.json`: the authored binding from a
#: reference fact's `canonical_id` to the key that fact's entity carries in a candidate document.
#: It joins this delta rather than `EXPECTED_SCHEMA_FILES` for the reason the four above do, and it
#: is an *arxml* schema in the sense that matters here -- its `candidate_key` is
#: `normalized-architecture-graph`'s own `key`, `$ref`ed rather than restated, so the two cannot
#: drift into two spellings of one identity shape.
#: M3B-2a's task 6 adds `architecture-comparison-result.schema.json`: what one comparison produced,
#: and the **only** artifact of that comparison that crosses a boundary -- the CLI writes it and
#: M3B-2b's views read it. The difference the oracle reads is deliberately *not* a committed schema
#: for exactly that reason: nothing outside the oracle reads a difference, so an `$id` there would
#: buy a fixture directory, two inventory entries and a packaging obligation in exchange for a
#: second spelling of three tuples. It joins this delta rather than `EXPECTED_SCHEMA_FILES` for the
#: reason the five above do, and it restates nothing: `kind` `$ref`s the catalog's new
#: `architecture_finding_kind`, `finding` `$ref`s the committed `finding` schema, and the input
#: digests `$ref` `arxml-schema-validation`'s own `sha256`.
EXPECTED_ARXML_SCHEMAS = {
    "architecture-comparison-result.schema.json",
    "architecture-identity-map.schema.json",
    "arxml-schema-validation.schema.json",
    "arxml-schema-validation-record.schema.json",
    "normalized-architecture-graph.schema.json",
    "normalized-architecture-projection.schema.json",
}

#: Arxml conformance fixtures, as paths **relative to `tools/assessment/`** (e.g.
#: `fixtures/arxml/hostile/billion-laughs.arxml`), exactly as `EXPECTED_FIXTURE_FILES` is stated.
#: A declared delta over that set, never an addition to it. Grown by tasks 2-5: the hostile
#: untrusted-input fixtures, the project-authored XSD closure fixtures, and the `valid/`+`invalid/`
#: conformance fixtures for the two schemas above.
#:
#: Task 2 declared the **hostile** set: one document per attack the loader must refuse, each pinned to
#: its own refusal reason by `test_arxml_loading.py`. They are `.arxml` rather than `.xml` because
#: that is what a candidate export is called and what the CLI verb is pointed at, and they are
#: committed rather than generated because each one is a *classification* vector -- the reason a
#: document is refused for is the part two readers of this code could disagree about, and a generated
#: fixture would let that disagreement travel silently. The one deliberate exception is the
#: oversized-document case, generated in the test: a >64 MiB file would be paid for by every clone
#: forever, to exercise a comparison of two integers.
#:
#: Every file here is project-authored and carries a leading XML comment saying so. None is derived
#: from an AUTOSAR artifact: the root element name and the `r4.0` namespace are the only two ARXML
#: facts they contain, and both are already public in every reference file this repository ships.
#: Task 3 declared the **schema closure** set, under the single allowlisted directory
#: `fixtures/arxml/schema/`. Every one of them is a tiny XSD *this project wrote*: nothing here is
#: derived from an AUTOSAR artifact, which is what makes them committable and what lets tasks 3-6 be
#: testable while the licensed schema exists only on the operator's machine. Each carries the
#: project-authored marker on its first line and is held under 16 KiB by
#: `test_arxml_schema_source.py`'s allowlist guard -- the AUTOSAR schema is megabytes, so the size cap
#: alone makes smuggling one into the allowlist impossible by accident.
#:
#: They are grouped one directory per *closure shape*, because a schema directory is what the
#: operator names and each test names its own: self-contained, a sibling import, an entry below the
#: directory root, two files called `types.xsd` in different subdirectories (the case a basename-keyed
#: digest map would silently lose), an import escaping the directory, an import naming an http URL,
#: and an import of a file that is not there. `outside/types.xsd` is deliberately a sibling of
#: `escaping-import/` rather than a member of it: it is the file that fixture's import escapes to.
#:
#: Task 4 declared the **conformance** set for `arxml-schema-validation.schema.json`, under
#: `fixtures/arxml-validation/`: `valid/` covers every shape the schema must accept -- a verdict
#: either way, and each of the four blocked reasons, including the one document that could not even
#: be hashed -- and `invalid/` covers every invariant it must reject, each fixture named for the
#: violation it provokes and pinned to it by an expectation table rather than merely asserted to
#: fail. Two of them are worth the words: `violation-carrying-a-message` is what keeps the no-leak
#: rule surviving a future well-meaning edit, and `absolute-closure-digest-key` is what keeps the
#: operator's filesystem out of a document that gets committed.
#:
#: Task 5 declared the **record** set, under `fixtures/arxml-record/`, and these are `.yaml` rather
#: than `.json` because a record is committed beside the documents it describes and read by humans
#: first -- the same reasoning that put `PROVENANCE.md` and the remediation specs beside the
#: reference. `valid/` covers the four shapes the aggregate must accept (one document, several, an
#: all-`blocked` run with no schema at all, and the mixed run where the schema resolved and one
#: document was refused by the loader) and `invalid/` covers the eight it must reject. Two absences
#: are as deliberate as the presences: there is no "unsorted documents" fixture, because JSON Schema
#: cannot express lexicographic order and such a fixture would be schema-*valid*, and no "duplicate
#: path" one, because a duplicate is unrepresentable once `documents` is keyed. Byte-stability is a
#: writer property and is asserted procedurally in `test_arxml_record.py` instead.
#:
#: The first review round added the twelve `invalid/` record fixtures whose invariants had none --
#: `minProperties`, the `validated_at` pattern, the `schema_version` `const`, both directions of the
#: `invalid` <-> `violations` correspondence, the `blocked` half of the `reason` biconditional, the
#: null-digest rule, both `required` lists, the `sha256` pattern CI compares against, and the
#: backslash and repeated-separator clauses of `relative_path` -- each confirmed unguarded by
#: deleting the rule and watching every other fixture stay green. It also added the one `valid/`
#: fixture using `validator-unavailable` and `schema-incomplete`, the two run-scoped reasons that
#: keep their schema block: without it, narrowing the rule that forbids `schema-unavailable` beside
#: a resolved schema to forbid those two as well would have gone undetected.
#:
#: The second review round added the two line-break fixtures. Every `^...$` pattern in both schemas
#: was bypassable by a value carrying a newline -- Python's `re` matches `$` before a trailing one
#: and `.` does not cross an embedded one -- so a `..`-bearing document key, a non-canonical digest
#: and a climbing closure key were all accepted at the reading boundary the record is distrusted at.
#: One fixture per schema, in the two shapes that defeat the anchors differently.
#:
#: The fourth review round added four, for the two contract changes it settled. A not-well-formed
#: document and one whose root is not `AUTOSAR` became `invalid` carrying `document-not-well-formed`
#: rather than `blocked`, which made a violation's structural address nullable -- so one `valid/`
#: fixture per schema carries that shape, and one `invalid/` fixture pins the rule that only a
#: whole-document violation may go without an address. And the record gained the `validator` block
#: that lets it reproduce its own verdict, with `no-validator-beside-a-verdict` as the non-vacuity
#: proof of the invariant that came with it.
#:
#: M3B-1b task 1 declared the **normalized graph** and **projection** conformance sets, under
#: `fixtures/normalized-graph/` and `fixtures/normalized-projection/`. They are `.json` rather than
#: `.yaml` because a graph is machine output that travels between two milestones, never a
#: hand-maintained artifact like the record beside the reference. `valid/` covers the shapes each
#: schema must accept -- an empty graph, one with every entity kind populated, one whose only content
#: is unknown entities, one carrying foreign-namespace nodes, and the three collision shapes that
#: matter: two **differing** occurrences in one collection (a P-port and an R-port, so a fixture
#: whose occurrences were identical could not have passed with one of them dropped), occurrences in
#: two *different* collections, and one tagged `unknown`. `invalid/` covers what each must reject: a
#: missing `schema_version`, a `key` wearing a positional index, a `path` missing one, an absolute
#: path in `source.file_name`, an entity with no `location`, a duplicate group with fewer than two
#: occurrences, an occurrence whose `record` shape contradicts its `collection` tag, and -- on the
#: projection side -- a document still carrying `source` or `unmodelled_nodes`, an entity still
#: carrying a `path`, and an occurrence still carrying a `location`.
#:
#: One absence is as deliberate as the presences: there is **no** "key present in both `entities` and
#: `duplicate_entities`" fixture. JSON Schema compares no key sets across subtrees, so such a
#: document is schema-*valid* -- `test_arxml_graph_schema.py` validates one to prove it -- and a
#: fixture claiming otherwise would assert something the schema never said. Disjointness is the
#: reader's invariant and is asserted procedurally in task 2, the same treatment sortedness got in
#: M3B-1a's record.
#:
#: M3B-1b task 4 declared the **candidate** set, under `fixtures/arxml/candidate/`: whole ARXML
#: documents this reader is pointed at, deliberately shaped unlike the EPB reference in every way a
#: reader could otherwise have learned from it by accident -- the namespace under a prefix rather
#: than as the default, packages three deep rather than two, the packages in the reverse order,
#: connectors in their real `PROVIDER-IREF`/`INNER-PORT-IREF` spelling rather than in the
#: `<ENDPOINT COMPONENT=".." PORT=".."/>` shape the reference had invented for itself, and
#: `INTERNAL-BEHAVIORS` where the reference then wrote `INTERNAL-BEHAVIOR` (both since remediated).
#: A reader tested only against the file this project wrote proves only that it can read that file.
#:
#: Every one of them was authored against the **official AUTOSAR R22-11 schema on the operator's
#: machine** and checked against it -- element names, nesting and attribute spellings are the
#: schema's, not plausible inventions. No byte of the schema is committed, quoted or derived here;
#: what these fixtures carry are AUTOSAR element names, which every reference ARXML in this tree
#: already contains in public. Seven of the nine are schema-*valid* against R22-11. The two that are
#: not depart in exactly the places their own headers name, and in both cases the departure is the
#: point: `vendor-extension.arxml` carries foreign-namespace elements, which R22-11 forbids by
#: construction (it declares no `xsd:any` anywhere at all) and which tool vendors ship regardless;
#: `repaired-identifiers.arxml` carries short names and a reference path that violate the
#: `IDENTIFIER` and reference productions, which is exactly the document an assessed party can hand
#: over and which `xavet arxml validate`, not this reader, is what reports.
#:
#: One document per thing that can go wrong, because a fixture answering two questions answers
#: neither when it fails: `prefixed-composition` for prefix, nesting, order and every modelled
#: collection at once; `component-without-ports` for the empty cases (`ports: []`, an interface
#: nothing references, `data_elements: []`); `dangling-interface-reference` for the rule that a
#: `*-REF` becomes the key it names whether or not that key exists; `colliding-keys` for both
#: collision shapes, with its same-collection pair deliberately **differing** (a P-port and an
#: R-port) so a fixture that would still pass with one occurrence dropped cannot be mistaken for
#: coverage; `vendor-extension` for the six ways the namespace rule can be got wrong at once --
#: classification, value reading and ownership, the last of them an entire AUTOSAR port written
#: inside a vendor wrapper; `nested-data-types` for the entity-inside-an-entity shape
#: that defeats a search which descends past a child's own `SW-DATA-DEF-PROPS`; `port-variants` for
#: the port and connector spellings the reference never writes (`PR-PORT-PROTOTYPE`,
#: `PORT-PROTOTYPE-BLUEPRINT`, and a `MAPPING-REF` that is not an endpoint);
#: `preserved-whitespace` for `xml:space` where it actually reaches a modelled value; and
#: `repaired-identifiers` for every shape whose key this reader has to escape.
#:
#: M3B-1b task 5 declared the **equivalence set**, under `fixtures/arxml/equivalent/`. Where the
#: candidate set is one document per thing that can go wrong, this one is one *model* written five
#: ways: `baseline.arxml`, and four documents each differing from it in exactly one dimension and in
#: nothing else -- `reordered` (a permutation of every unordered AUTOSAR collection the document
#: has: `AR-PACKAGES`, `ELEMENTS`, `PORTS` and `DATA-ELEMENTS`, each identified by a `SHORT-NAME`
#: rather than by position), `prefixed` (the same URI under `ar:` rather than as the default
#: namespace), `respaced` (four-space indentation, a start tag broken across two lines, and a
#: `PERIOD` written padded) and `renamed-port` (one port's `SHORT-NAME`).
#:
#: The last of those is the control and is deliberately **not** equivalent. Invariance alone is
#: satisfiable by a projection that describes nothing -- one that dropped short names, ports or keys
#: would be order-, prefix- and whitespace-invariant and worthless -- so the suite asserts the other
#: half beside it: a document differing in the *model* must project differently.
#:
#: "In exactly one dimension" is asserted mechanically rather than trusted, because an accidental
#: second difference would make the invariance narrower than it claims: the prefixed document is
#: asserted to *be* the baseline with the prefix applied, the reordered one to hold the same lines in
#: a different order, the respaced one to be identical once whitespace is collapsed, and the control
#: to differ in exactly one line. All five were checked against the official AUTOSAR R22-11 schema on
#: the operator's machine before they were committed, and all five are schema-valid; no byte of that
#: schema is committed, quoted or derived here.
#:
#: M3B-2a task 8 declared the **seeded-comparison set**, which is three directories holding one
#: bundle family: `fixtures/arxml/seeded/` (the reference document, the known-good candidate and
#: seven candidates each differing from it in exactly one thing; M3C-0 added two more, task 7's
#: `vendor-package` and the code review's `vendor-unit`),
#: `fixtures/identity-map/seeded/` (one authored map, shared by all of them) and
#: `fixtures/comparison-records/` (one hand-authored schema-validation record per candidate, with
#: that candidate's digest pinned). They are declared together because they are used together:
#: `compare` reads all three plus a per-test policy, and a bundle missing any one of them refuses
#: instead of comparing.
#:
#: Every one of the eleven documents was authored against the **official AUTOSAR R22-11 schema on
#: the operator's machine** and checked against it, and all eleven are schema-*valid* -- which is the
#: point of this set. A seeded defect has to be **semantic**: a fixture that failed to parse, or
#: that broke a content model, would produce a refusal or a repair rather than the finding it is
#: named for, and the test asserting "its predefined finding and no others" would then pass for the
#: wrong reason. No byte of that schema is committed, quoted or derived here.
#: `identity-mismatch.arxml` is worth the words: it declares one short name twice under one
#: component, which AUTOSAR forbids as a *model* constraint that R22-11 does not state in the XSD --
#: schema-valid and wrong, which is exactly the shape an export takes when two generators write into
#: one file.
EXPECTED_ARXML_FIXTURES = {
    "fixtures/arxml-record/invalid/absolute-document-key.yaml",
    "fixtures/arxml-record/invalid/backslash-in-a-document-key.yaml",
    "fixtures/arxml-record/invalid/blocked-document-without-a-reason.yaml",
    "fixtures/arxml-record/invalid/document-digest-not-a-sha256.yaml",
    "fixtures/arxml-record/invalid/document-missing-its-violations-key.yaml",
    "fixtures/arxml-record/invalid/invalid-outcome-carrying-no-violations.yaml",
    "fixtures/arxml-record/invalid/no-document-at-all.yaml",
    "fixtures/arxml-record/invalid/no-validator-beside-a-verdict.yaml",
    "fixtures/arxml-record/invalid/null-digest-beside-a-verdict.yaml",
    "fixtures/arxml-record/invalid/line-break-in-a-document-key.yaml",
    "fixtures/arxml-record/invalid/parent-segment-in-a-document-key.yaml",
    "fixtures/arxml-record/invalid/record-missing-validated-at.yaml",
    "fixtures/arxml-record/invalid/repeated-separator-in-a-document-key.yaml",
    "fixtures/arxml-record/invalid/timestamp-validated-at.yaml",
    "fixtures/arxml-record/invalid/unknown-record-schema-version.yaml",
    "fixtures/arxml-record/invalid/valid-outcome-carrying-violations.yaml",
    "fixtures/arxml-record/invalid/per-document-schema-block.yaml",
    "fixtures/arxml-record/invalid/reason-set-on-a-valid-document.yaml",
    "fixtures/arxml-record/invalid/resolved-schema-beside-a-blanket-schema-unavailable.yaml",
    "fixtures/arxml-record/invalid/schema-missing-release.yaml",
    "fixtures/arxml-record/invalid/schema-null-beside-a-valid-document.yaml",
    "fixtures/arxml-record/invalid/violation-carrying-a-message.yaml",
    "fixtures/arxml-record/valid/a-not-well-formed-document.yaml",
    "fixtures/arxml-record/valid/all-blocked-with-no-schema.yaml",
    "fixtures/arxml-record/valid/blocked-validator-unavailable-and-schema-incomplete.yaml",
    "fixtures/arxml-record/valid/mixed-run-with-an-unreadable-document.yaml",
    "fixtures/arxml-record/valid/one-document.yaml",
    "fixtures/arxml-record/valid/several-documents.yaml",
    "fixtures/arxml-validation/invalid/absolute-closure-digest-key.json",
    "fixtures/arxml-validation/invalid/blocked-outcome-without-a-reason.json",
    "fixtures/arxml-validation/invalid/document-digest-not-a-sha256.json",
    "fixtures/arxml-validation/invalid/line-break-in-a-closure-digest-key.json",
    "fixtures/arxml-validation/invalid/null-path-on-an-element-violation.json",
    "fixtures/arxml-validation/invalid/resolved-schema-beside-a-schema-unavailable-reason.json",
    "fixtures/arxml-validation/invalid/schema-missing-release.json",
    "fixtures/arxml-validation/invalid/schema-null-beside-a-valid-outcome.json",
    "fixtures/arxml-validation/invalid/unknown-violation-kind.json",
    "fixtures/arxml-validation/invalid/valid-outcome-carrying-a-reason.json",
    "fixtures/arxml-validation/invalid/valid-outcome-carrying-violations.json",
    "fixtures/arxml-validation/invalid/valid-outcome-without-a-digest.json",
    "fixtures/arxml-validation/invalid/violation-carrying-a-message.json",
    "fixtures/arxml-validation/valid/blocked-document-unreadable-without-a-digest.json",
    "fixtures/arxml-validation/valid/blocked-document-unreadable.json",
    "fixtures/arxml-validation/valid/blocked-schema-incomplete.json",
    "fixtures/arxml-validation/valid/blocked-schema-unavailable.json",
    "fixtures/arxml-validation/valid/blocked-validator-unavailable.json",
    "fixtures/arxml-validation/valid/invalid-outcome-not-well-formed.json",
    "fixtures/arxml-validation/valid/invalid-outcome.json",
    "fixtures/arxml-validation/valid/valid-outcome.json",
    "fixtures/arxml/candidate/colliding-keys.arxml",
    "fixtures/arxml/candidate/component-without-ports.arxml",
    "fixtures/arxml/candidate/dangling-interface-reference.arxml",
    "fixtures/arxml/candidate/nested-data-types.arxml",
    "fixtures/arxml/candidate/port-variants.arxml",
    "fixtures/arxml/candidate/prefixed-composition.arxml",
    "fixtures/arxml/candidate/preserved-whitespace.arxml",
    "fixtures/arxml/candidate/repaired-identifiers.arxml",
    "fixtures/arxml/candidate/vendor-extension.arxml",
    "fixtures/arxml/equivalent/baseline.arxml",
    "fixtures/arxml/equivalent/prefixed.arxml",
    "fixtures/arxml/equivalent/renamed-port.arxml",
    "fixtures/arxml/equivalent/reordered.arxml",
    "fixtures/arxml/equivalent/respaced.arxml",
    "fixtures/arxml/hostile/billion-laughs.arxml",
    "fixtures/arxml/hostile/deep-nesting.arxml",
    "fixtures/arxml/hostile/dtd-internal-subset.arxml",
    "fixtures/arxml/hostile/external-entity-local-file.arxml",
    "fixtures/arxml/hostile/quadratic-blowup.arxml",
    "fixtures/arxml/hostile/root-not-autosar.arxml",
    "fixtures/arxml/schema/escaping-import/root.xsd",
    "fixtures/arxml/schema/http-import/root.xsd",
    "fixtures/arxml/schema/missing-import/root.xsd",
    "fixtures/arxml/schema/nested-entry/common/entry.xsd",
    "fixtures/arxml/schema/nested-entry/shared/types.xsd",
    "fixtures/arxml/schema/outside/types.xsd",
    "fixtures/arxml/schema/same-basename/a/types.xsd",
    "fixtures/arxml/schema/same-basename/b/types.xsd",
    "fixtures/arxml/schema/same-basename/root.xsd",
    "fixtures/arxml/schema/self-contained/root.xsd",
    "fixtures/arxml/schema/sibling-import/root.xsd",
    "fixtures/arxml/schema/sibling-import/types.xsd",
    # M3B-2a task 8's **seeded-comparison** set. One reference document, one known-good candidate
    # and, with M3C-0's two below, nine candidates that are the known-good one with exactly one
    # thing changed -- the eight seeded-defect documents realizing the roadmap's five defect
    # classes ("wrong direction/binding" is one clause and two fixtures, "forbidden extra entity"
    # one clause and three since the calibration), plus the `enum_literals` ordering case the exit
    # condition does not name.
    # `reference.arxml` is the expected side: the document the seeded facts are declared against and
    # the one M3B-1b's reader derives the expected projection from. Every candidate is a document in
    # a *different key space* from it, with its packages named and ordered differently, so a
    # comparison that agreed only because both sides spell their keys the same way fails rather than
    # passes.
    "fixtures/arxml/seeded/forbidden-extra-entity.arxml",
    "fixtures/arxml/seeded/identity-mismatch.arxml",
    "fixtures/arxml/seeded/invalid-reference.arxml",
    "fixtures/arxml/seeded/known-good.arxml",
    "fixtures/arxml/seeded/missing-port.arxml",
    "fixtures/arxml/seeded/reference.arxml",
    "fixtures/arxml/seeded/reordered-enum-literals.arxml",
    "fixtures/arxml/seeded/wrong-binding.arxml",
    "fixtures/arxml/seeded/wrong-direction.arxml",
    # M3C-0 task 7's mutant, in the first family: the known-good candidate plus a top-level
    # `/Vendor` package holding one interface with one data element. The calibration stopped
    # reporting a candidate's own packages and the content of its matched entities as unexpected;
    # this is the document that proves it still reports a package nothing selected, with everything
    # inside it, under `forbid`.
    "fixtures/arxml/seeded/vendor-package.arxml",
    # M3C-0's code-review mutant, in the first family: the known-good candidate with its matched
    # data type re-bound by a `UNIT-REF` to a unit under a top-level `/Vendor` package. The rule
    # as first written let that reference account for the unit and its containers with zero
    # findings; this is the document that proves a matched record's reference does not vouch for
    # a package nothing matched sits in.
    "fixtures/arxml/seeded/vendor-unit.arxml",
    # The owner-qualified-identity plan's second seeded family (task 5): a reference whose two
    # components `Left` and `Right` each own a port `In` and a port `Out`, a known-good candidate
    # reproducing all four, and a wrong-direction candidate flipping `Right/In` only. The finding
    # is reported against `port/authored/Right/In`, which is what the owner-qualified id and the
    # `(collection, source, owner, short name)` join are for.
    "fixtures/arxml/seeded/same-named-ports-known-good.arxml",
    "fixtures/arxml/seeded/same-named-ports-reference.arxml",
    "fixtures/arxml/seeded/same-named-ports-wrong-direction.arxml",
    # M3B-2a task 8's **schema-validation records**, one per seeded candidate and none for the
    # reference: `compare` requires a digest-matched record for the document it is *pointed at* and
    # refuses without one, so a seeded fixture with no record would refuse rather than exhibit its
    # defect, and its test would pass for the wrong reason. Hand-authored with pinned digests --
    # the official schema is licensed and gitignored, so no `valid` record for a project-authored
    # fixture can be produced on a machine without it -- and each reports `blocked`, which is what
    # CI genuinely produces and what makes one `validation-not-clean` finding part of every seeded
    # fixture's expected set.
    "fixtures/comparison-records/forbidden-extra-entity.record.yaml",
    "fixtures/comparison-records/identity-mismatch.record.yaml",
    "fixtures/comparison-records/invalid-reference.record.yaml",
    "fixtures/comparison-records/known-good.record.yaml",
    "fixtures/comparison-records/missing-port.record.yaml",
    "fixtures/comparison-records/reordered-enum-literals.record.yaml",
    "fixtures/comparison-records/same-named-ports-known-good.record.yaml",
    "fixtures/comparison-records/same-named-ports-wrong-direction.record.yaml",
    "fixtures/comparison-records/vendor-package.record.yaml",
    "fixtures/comparison-records/vendor-unit.record.yaml",
    "fixtures/comparison-records/wrong-binding.record.yaml",
    "fixtures/comparison-records/wrong-direction.record.yaml",
    # The record of M3C-0 task 8's **known-good EPB export**. The export itself is not here: it is made
    # from AUTOSAR material, and `exclude-package-data` keeps it out of the wheel. It is the two TRUSTED
    # reference documents' `AR-PACKAGE` subtrees under one `<AUTOSAR>` root, byte for byte, minus the
    # derived subset's `PortPrototypeBlueprints` package -- generated by
    # `tests/_epb_candidate.py:build_known_good_export` and drift-tested against the committed bytes,
    # never edited. It is the candidate the calibration plan's exit condition is measured on (under
    # `forbid` with no allow-list it compares to exactly the blocked schema verdict) and the one M3C's
    # acceptance compares. In directories of their own, `arxml/epb/` and `comparison-records/epb/`,
    # because the seeded directories' own files are asserted to be exactly the seeded set. The record
    # is the seeded shape, `blocked` for `schema-unavailable`, for the reason above; the export's
    # verdict against the licensed closure is recorded in `reference/epb/PROVENANCE.md`.
    "fixtures/comparison-records/epb/known-good-export.record.yaml",
    # M3B-2a task 1's identity-map conformance fixtures. YAML rather than JSON because the map is
    # *authored* -- it is the one comparator input a human writes by hand, and it carries a header
    # comment saying why each fixture is the shape it is. Three `valid/` (a minimal map, one binding
    # every entity collection, and a deliberately partial one -- partial is legal, and incompleteness
    # is what the comparator reports) and six `invalid/`, each failing for exactly one named reason.
    "fixtures/identity-map/invalid/candidate-key-carrying-a-positional-index.yaml",
    "fixtures/identity-map/invalid/empty-reference-version.yaml",
    "fixtures/identity-map/invalid/entry-key-that-is-not-a-canonical-id.yaml",
    "fixtures/identity-map/invalid/missing-capability-id.yaml",
    "fixtures/identity-map/invalid/unknown-schema-version.yaml",
    "fixtures/identity-map/invalid/unknown-top-level-key.yaml",
    "fixtures/identity-map/valid/deliberately-partial.yaml",
    "fixtures/identity-map/valid/every-collection.yaml",
    "fixtures/identity-map/valid/minimal-map.yaml",
    # M3B-2a task 8's seeded map: **one** map for all ten seeded bundles, because they share one
    # candidate key space by construction -- each is the known-good document with one thing changed.
    # Sharing it is what makes each seeded fixture a statement about its *document* rather than
    # about a map authored to provoke the finding, which matters most for `identity-mismatch`.
    "fixtures/identity-map/seeded/seeded-candidate.yaml",
    # The second seeded family's map: one for both `same-named-ports-*` candidates, for the same
    # reason, binding `port/authored/Left/In` and `port/authored/Right/In` as two facts to two keys.
    "fixtures/identity-map/seeded/same-named-ports.yaml",
    # M3B-2a task 6's comparison-result conformance fixtures. JSON rather than YAML because a result
    # is machine output written by the CLI and read by a later milestone's views, never a
    # hand-maintained artifact like the identity map beside it -- the same distinction that made the
    # graph and projection fixtures JSON and the record's YAML. Two `valid/`: an **empty** result,
    # because a candidate holding what the contract selected produces no result at all and a schema
    # that could not express a clean comparison would make this plan's exit condition
    # unrepresentable; and one carrying **one of every kind**, which is what ties the fixture set to
    # the catalog term rather than to whichever kinds happened to be implemented first. Two
    # `invalid/`: a kind the vocabulary does not carry (spelled plausibly on purpose --
    # `wrong-direction` is what somebody would invent), and a finding that never got stamped,
    # missing the `detected_at` that makes a comparison's determinism checkable at all.
    "fixtures/comparison-result/invalid/finding-missing-a-required-field.json",
    "fixtures/comparison-result/invalid/unrecognized-kind.json",
    "fixtures/comparison-result/valid/empty-result.json",
    "fixtures/comparison-result/valid/one-of-every-kind.json",
    "fixtures/normalized-graph/invalid/absolute-source-file-name.json",
    "fixtures/normalized-graph/invalid/defect-carrying-an-address.json",
    "fixtures/normalized-graph/invalid/defect-of-an-unrecognized-kind.json",
    "fixtures/normalized-graph/invalid/duplicate-with-one-occurrence.json",
    "fixtures/normalized-graph/invalid/entity-without-a-location.json",
    "fixtures/normalized-graph/invalid/key-carrying-a-positional-index.json",
    "fixtures/normalized-graph/invalid/missing-schema-version.json",
    "fixtures/normalized-graph/invalid/occurrence-record-contradicting-its-collection.json",
    "fixtures/normalized-graph/invalid/path-without-a-positional-index.json",
    "fixtures/normalized-graph/valid/defects-of-every-kind.json",
    "fixtures/normalized-graph/valid/duplicate-across-two-collections.json",
    "fixtures/normalized-graph/valid/duplicate-differing-occurrences-in-one-collection.json",
    "fixtures/normalized-graph/valid/duplicate-with-an-unknown-occurrence.json",
    "fixtures/normalized-graph/valid/every-entity-kind.json",
    "fixtures/normalized-graph/valid/foreign-namespace-nodes.json",
    "fixtures/normalized-graph/valid/minimal-graph.json",
    "fixtures/normalized-graph/valid/only-unknown-entities.json",
    "fixtures/normalized-projection/invalid/entity-carrying-a-path.json",
    "fixtures/normalized-projection/invalid/occurrence-carrying-a-location.json",
    "fixtures/normalized-projection/invalid/projection-carrying-source.json",
    "fixtures/normalized-projection/invalid/projection-carrying-unmodelled-nodes.json",
    "fixtures/normalized-projection/valid/defects-of-every-kind.json",
    "fixtures/normalized-projection/valid/duplicates-in-one-collection-and-across-two.json",
    "fixtures/normalized-projection/valid/every-entity-kind.json",
    "fixtures/normalized-projection/valid/minimal-projection.json",
}


# --------------------------------------------------------------------------
# M3B-2a compare delta sets.
#
# The fourth application of the conversion M2Db-1 Task 1 performed for the protocol package and
# M3B-1a Task 1 for the validator: a new package declares its own sets, they grow in the same task
# and the same commit that adds the file they name, and `REQUIRED_MODULES` stays "M2Da's thirty plus
# exactly the declared deltas".
#
# Kept **separate** from the arxml sets even though the two packages are one milestone apart and
# `compare/` consumes `arxml/`. `test_packaging.py` checks each set against the wheel's members
# *under that package's own path*, so a module living elsewhere could never satisfy the other's
# assertion -- and the two surfaces must be able to move independently, which a merged set would
# quietly prevent. `tools.assessment.compare` is registered in `[tool.setuptools] packages` in this
# same task, per `pyproject.toml`'s own stated convention: an unregistered package is simply absent
# from every wheel however many modules the source tree holds, and no source-tree scan can see the
# difference.
# --------------------------------------------------------------------------

#: The compare package's path inside the wheel (and inside the source tree).
COMPARE_PACKAGE_PATH = "tools/assessment/compare"

#: Substantive compare modules, repo-relative, in the same shape as `REQUIRED_MODULES`. **Never** an
#: `__init__.py`, for the reason neither `EXPECTED_PROTOCOL_MODULES` nor `EXPECTED_ARXML_MODULES`
#: holds one: the inventory guards filter package markers out of their on-disk scans, so a marker
#: declared here would make them unsatisfiable. Markers go in
#: `EXPECTED_COMPARE_PACKAGE_MARKERS` instead.
#:
#: Task 2 declared `identity.py`: the authored map, loaded into the lookup **both** directions of a
#: comparison need, plus the two checks no schema can make. Two facts bound to one candidate key is
#: a *refusal* -- the reverse lookup would not be a function, and a finding would cite whichever
#: binding was built last -- while a `canonical_id` the contract's manifest does not carry is a
#: reported *condition*, because a fact that cannot be assessed is something an assessor must be
#: told rather than something to crash over.
#:
#: Task 3 declared `expected.py`: the side a candidate is compared *against*, re-derived by M3B-1b's
#: reader over the reference's own documents rather than converted from a committed expectation, so
#: that a difference between the two sides cannot be an artifact of two readings. It holds no
#: reference knowledge -- the manifest's collection tokens, the tag naming each document and the
#: coverage exceptions all arrive as an already-loaded join configuration, which is what keeps Task
#: 9's source scan of this package meaningful.
#:
#: Task 4 declared `diff.py`: the pure difference between the two sides. It is the module that makes
#: a comparison possible at all rather than merely noisy -- both sides' reference-bearing fields are
#: translated into `canonical_id` space before anything is compared, so a matched pair whose keys
#: differ only by identifier space reports nothing, and the roadmap's "wrong binding" defect stays
#: visible instead of hiding among a mismatch on every entity. It returns an internal frozen
#: dataclass rather than a committed schema, deliberately: nothing outside the oracle reads a
#: difference, and the boundary is enforced by the value carrying no severity field.
#:
#: Task 5 declared `consistency.py`: what one candidate document says about *itself*. A `*_key`
#: naming a key nothing defines is a defect of that document whether or not a reference project
#: exists, and M3B-1b emits one deliberately -- "a dangling reference is data, not an error" -- so
#: the check reads the candidate projection alone, with no expected side to make a property of one
#: document contingent on another. It also owns the rule that an `identity-collision` suppresses the
#: missing-entity report for the same `canonical_id`, since a collided key is by construction absent
#: from `entities` and both reports would describe one condition.
#:
#: Task 6 declared `oracle.py`: the judgement, and the only module in this package that consults a
#: policy. It reads **five** inputs -- the difference, the candidate projection alone, the candidate
#: joined with the map, the map joined with the fact manifest, and the schema-validation record --
#: each a separate parameter so that their independence is demonstrable rather than asserted, and it
#: emits unattributed `FindingDraft`s: a timestamp taken inside a comparison would destroy the
#: byte-identical-output property this milestone's exit condition names. The kinds it may emit are
#: closed in three places held to being one -- its own `FINDING_KINDS`, the catalog's
#: `architecture_finding_kind`, and what it actually emits -- and three of the eleven are aliased from
#: the producing module's own reason constant, so those cannot drift at all.
#:
#: Task 7 declared `comparison.py`: the edge. Everything above it is a function of already-loaded
#: values -- no other module in this package opens a file it was not handed, and none of them knows
#: what time it is. This one reads the five documents `xavet arxml compare` names, refuses a
#: comparison whose candidate provenance the schema-validation record does not establish (an absent
#: record, one naming no such document, one filing it with no digest, one describing other bytes),
#: runs the core over them and stamps what comes back: `applicability.to_finding` for the
#: attribution, an injected clock for `detected_at`, and a digest of the finding's own content for
#: the `id`. It is what makes "the core stays clockless" a property of the artifact rather than only
#: of the core.
#:
#: The refactor round after Task 10 declared `reading.py`: the one way this package reads a YAML
#: input somebody else may have written. Four readers -- the identity map, the join configuration,
#: the fact manifest and the three documents `comparison.py` opens -- had each grown their own
#: sequence, and the four had drifted on all three of the things a reader can drift on: the byte
#: bound, the catch tuple, and the sentence a refusal is phrased in. One sequence here, with each
#: caller supplying only what is genuinely its own -- its exception class, its two reason constants
#: and the label a message names the document by -- so a bound added to it is added to all four at
#: once. That is not hypothetical: the alias refusal is a bound the four would otherwise have needed
#: four times. It knows what none of those reasons mean, which is what keeps it below `identity.py`
#: in the package's import order and free of every module in it.
EXPECTED_COMPARE_MODULES = {
    "tools/assessment/compare/comparison.py",
    "tools/assessment/compare/consistency.py",
    "tools/assessment/compare/diff.py",
    "tools/assessment/compare/expected.py",
    "tools/assessment/compare/identity.py",
    "tools/assessment/compare/oracle.py",
    "tools/assessment/compare/reading.py",
}

#: The modules M3A-1 adds **under `workbench/`**, repo-relative. A fifth declared delta over M2Da's
#: thirty, applying the rule the four above apply, for the same reason: `workbench/` is judged by
#: two exact guards -- the coverage scan of `test_m2da_acceptance.py`, which must account for every
#: `.py` file under it, and the packaging inventory of `test_m2da_acceptance_inventory.py`, whose
#: baseline is "M2Da's fifteen plus exactly the declared deltas" -- and a module can only clear both
#: by being declared here in the commit that creates it.
#:
#: Task 1 declared `layout.py`: `ManifestLayout`, the field-less mixin that says *which* manifest
#: governs a root (`manifest_name`, `schema_name`, `status_values`), applies the one tracked-object
#: escape guard both roots need, and declares the abstract `to_manifest` each concrete layout
#: implements from its own fields. It exists because M3A-1 adds a second manifest-governed,
#: content-addressed, audited root beside M2Da's workspace, and two implementations of one
#: recovery-critical commit protocol would have to be kept in agreement by hand.
#: M3A-2a Task 8 declared `trial_service.py` here, in the commit that creates it and for the reason
#: this block already states: `workbench/` is judged by two exact guards, and a module clears both
#: only by being declared in the same change that adds the file. It is a `workbench/` source, so it
#: belongs to this set and not to `EXPECTED_ADMISSIBILITY_MODULES`; this set is already a term of the
#: `len(REQUIRED_MODULES)` arithmetic in `test_m2da_acceptance_inventory.py`, so that arithmetic
#: needs no edit for it.
#: M3A-2a Task 10 declared `evidence_service.py` on exactly the same footing, in the commit that
#: creates it: another `workbench/` source, so this set again and not the admissibility one, and
#: again no edit to the arithmetic that already counts this set.
#: M3A-2b Task 8 declared `checkpoint_service.py` the same way and in the same commit: the session's
#: fourth lifecycle -- the manifest-backed input checkpoint, and after it the operator result, the
#: recorded conflict resolution and the G0-G5 execution records -- is a `workbench/` source like its
#: three siblings, so it joins this set rather than `EXPECTED_ADMISSIBILITY_MODULES`, whose members
#: are top-level pure modules, and the arithmetic that already counts this set needs no edit.
#: M3C Tasks 6, 11 and 12 declared `comparison_service.py`, `report_service.py` and
#: `report_assembly.py` on the same footing.
EXPECTED_SESSION_MODULES = {
    "tools/assessment/workbench/layout.py",
    "tools/assessment/workbench/assessment_session.py",
    "tools/assessment/workbench/session_manifest.py",
    "tools/assessment/workbench/session_commit.py",
    "tools/assessment/workbench/bound_plan.py",
    "tools/assessment/workbench/participant_register.py",
    "tools/assessment/workbench/session_declarations.py",
    "tools/assessment/workbench/session_comparisons.py",
    "tools/assessment/workbench/published_report.py",
    "tools/assessment/workbench/session_service.py",
    "tools/assessment/workbench/participant_service.py",
    "tools/assessment/workbench/declaration_service.py",
    "tools/assessment/workbench/session_diagnostics.py",
    "tools/assessment/workbench/session_inspection.py",
    "tools/assessment/workbench/session_close_checks.py",
    "tools/assessment/workbench/session_close_service.py",
    "tools/assessment/workbench/session_view_service.py",
    "tools/assessment/workbench/session_repair_service.py",
    "tools/assessment/workbench/trial_records.py",
    "tools/assessment/workbench/trial_service.py",
    "tools/assessment/workbench/evidence_service.py",
    "tools/assessment/workbench/checkpoint_records.py",
    "tools/assessment/workbench/checkpoint_rules.py",
    "tools/assessment/workbench/input_checkpoint_service.py",
    "tools/assessment/workbench/checkpoint_service.py",
    "tools/assessment/workbench/resolution_service.py",
    "tools/assessment/workbench/gate_service.py",
    "tools/assessment/workbench/checkpoint_view_service.py",
    "tools/assessment/workbench/comparison_service.py",
    "tools/assessment/workbench/report_assembly.py",
    "tools/assessment/workbench/report_service.py",
    "tools/assessment/workbench/cli/session_commands.py",
    "tools/assessment/workbench/cli/_session_options.py",
    "tools/assessment/workbench/cli/session_setup_commands.py",
    "tools/assessment/workbench/cli/session_trial_commands.py",
    "tools/assessment/workbench/cli/session_evidence_commands.py",
    "tools/assessment/workbench/cli/session_input_checkpoint_commands.py",
    "tools/assessment/workbench/cli/session_outcome_commands.py",
    "tools/assessment/workbench/cli/session_report_commands.py",
    "tools/assessment/workbench/cli/session_lifecycle_commands.py",
}

#: The modules cleanup 4b splits out of M2Da's services, repo-relative: `frozen_bundle.py` and
#: `workspace_repair.py` from `workspace.py`, and `plan_freeze_service.py` from `plan_service.py`. A
#: delta set of its own because they belong to the workspace, where an assessment is planned, and
#: not to the session, where it is conducted: the import order `test_session_modules.py` holds
#: `EXPECTED_SESSION_MODULES` to is not theirs. They are under `workbench/`, so the same guards in
#: `test_m2da_acceptance.py` and `test_m2da_acceptance_inventory.py` read this set beside that one.
EXPECTED_WORKSPACE_MODULES = {
    "tools/assessment/workbench/frozen_bundle.py",
    "tools/assessment/workbench/workspace_repair.py",
    "tools/assessment/workbench/plan_freeze_service.py",
}

#: The **top-level** modules M3A-2a adds, repo-relative -- the counterpart of
#: `EXPECTED_ARXML_SHARED_MODULES`, and it exists for the identical reason that one does: a module
#: at the top level is under neither `arxml/` nor `workbench/`, so neither package-scoped delta set
#: could hold it, and declaring it in `EXPECTED_SESSION_MODULES` would make the guard-coverage
#: equality in `test_m2da_acceptance.py` unsatisfiable, since that scan reads `workbench/` sources
#: only. It gets its own `+ len(...)` term in the `len(REQUIRED_MODULES)` arithmetic of
#: `test_m2da_acceptance_inventory.py`; the literal that term is added to is not bumped.
#:
#: Declared in the task that creates the file rather than in this milestone's later packaging task,
#: for the reason `trial-execution-record.schema.json` was: a module and its declaration are one
#: change, not two, and every module in this package carries a test asserting its own membership.
#:
#: M3A-2a task 5 declared `admissibility.py`: the per-item admissibility rules and the
#: claim-relative precedence rules, derived on every read and never stored, because the facts they
#: are computed over keep changing after intake -- a trial closes, a superseding record lands, a
#: second item arrives with a different digest for the same artifact -- and a stored verdict would
#: then name a conclusion nothing recomputes and nothing compares.
#:
#: M3A-2b task 5 declared `input_checkpoint.py` on exactly the same footing, in the commit that
#: creates it: the manifest-backed input checkpoint's completeness rules -- the inventory the bound
#: `reference_input_manifest` obliges the operator to answer, which facts are still unanswered, what
#: is wrong with one answer, and the two statements `docs/assessment-methodology.md` derives from
#: the observed states. Another top-level pure module, so this set again and not the session one,
#: and again no edit to the arithmetic that already counts this set.
#:
#: M3C task 4 declared `finding_mapping.py` on the same footing: the pure finding-to-criterion
#: mapper, whose answer no record stores. M3C task 8 declared `verdicts.py`, the rules over it,
#: and task 10 `report.py`, which states both in one document.
#:
#: Cleanup 4a declared `assessment_plan_integrity.py`, split from `assessment_package_builder.py`.
#: It is here because it is a top-level module. Unlike the others it is not free of I/O: it reads the
#: criteria, the generation rules and the applicability matrix through `catalog_loader`.
EXPECTED_ADMISSIBILITY_MODULES = {
    "tools/assessment/admissibility.py",
    "tools/assessment/input_checkpoint.py",
    "tools/assessment/finding_mapping.py",
    "tools/assessment/verdicts.py",
    "tools/assessment/report.py",
    "tools/assessment/assessment_plan_integrity.py",
}

#: Session schema **filenames** (bare, as in `EXPECTED_SCHEMA_FILES`). A declared delta over that
#: literal rather than an addition to it, for the reason `EXPECTED_ARXML_SCHEMAS` is one: the count
#: of `EXPECTED_SCHEMA_FILES` is a pin several milestone acceptance suites assert against, so a
#: schema joins the shipped set through a named delta and never by growing that literal.
#:
#: M3A-1 task 4 declared `assessment-session.schema.json`: the manifest of the second
#: manifest-governed root -- the assessment session, where an assessment is *conducted*, as distinct
#: from the workspace where one is *planned* and which is terminal by design once its plan is frozen.
#: It is a separate document from `assessment-workspace.schema.json` rather than an optional half of
#: it because the two manifests genuinely differ: a session carries `session_id` and the
#: `plan_binding` that ties it, by content hash, to the frozen bundle its trials are attributable to,
#: and a workspace manifest carrying either would be malformed. What the two *share* -- the
#: `last_operation` five-field record -- is restated in the same shape on purpose, because it is the
#: same commit protocol committing a different root.
#: M3A-1 task 7 adds `participant-register.schema.json`: the register every M3A-2 attribution
#: resolves through, and the document `session open --confirm` freezes. It `$ref`s M1's frozen
#: `participant.schema.json` rather than restating a participant, so `declared_independence`'s
#: two required fields and the closed `participant_role` set keep exactly one definition.
#: M3A-1 task 8 adds `session-declaration.schema.json`: one developer-supplied document the
#: session was conducted under. Both kinds share it rather than getting a schema each, because
#: they differ only in `kind` -- and in whether they carry a `ref`, which the document expresses
#: as a conditional rather than leaving to the service, so a declaration read out of an archive
#: can be told well-formed from malformed without it.
#: M3A-2a task 3 adds `trial-execution-record.schema.json`: one operator attempt at one test case,
#: the record the open session M3A-1 built exists to produce and the one M3A-2b's checkpoints and
#: M3C's report are projections of. It joins this delta rather than `EXPECTED_SCHEMA_FILES` for the
#: reason stated above, and it is declared in the task that creates the file rather than in that
#: milestone's later packaging task, because the exact-equality drift guards over this directory
#: (`test_m2b2_acceptance.py`, `test_m2c2_acceptance.py`, `test_m2da_acceptance_inventory.py`) fail
#: the moment an undeclared schema lands -- a schema file and its declaration are one change, not
#: two.
#: M3A-2a task 4 adds `evidence-intake-record.schema.json`: one evidence item taken into a session,
#: hashes and provenance included. It is a second document rather than an extension of M1's
#: `evidence-reference.schema.json` because that one is frozen and `unevaluatedProperties: false`,
#: and four of the five facts admissibility turns on -- source independence, completeness, and the
#: binding to trial, configuration, checkpoint and artifact digest -- have nowhere to live in it. So
#: the frozen reference is `$ref`ed whole under `reference` and everything else is added beside it.
#: Declared in the task that creates the file, for the same reason the trial record above is.
#: M3A-2b task 2 adds `input-checkpoint-record.schema.json`: the manifest-backed input checkpoint of
#: one session -- for every selected reference fact of the bound bundle's `reference_input_manifest`,
#: the canonical id, the expected SUT-native id or mapping rule, the inspection method, the observed
#: state and an evidence reference. It is the one M3A-2b record kind that does *not* wrap a frozen M1
#: document: `operator-checkpoint.schema.json` is a pass/fail outcome of one test case, with
#: `test_case_ref` and `status` both required, while an input checkpoint is a per-fact inventory of a
#: session with no `test_status` of its own -- so wrapping would mean fabricating two required fields
#: that mean nothing, and a fabricated required field inside a frozen wrapper is worse than a
#: document of its own. Declared in the task that creates the file, for the reason the two M3A-2a
#: schemas above are.
#: M3A-2b task 3 adds `checkpoint-record.schema.json`: one recorded operator result for one control
#: point of one test case of one trial. Unlike the input checkpoint and exactly like the intake
#: record above, it *wraps* -- M1's frozen `operator-checkpoint.schema.json` is carried whole under
#: `checkpoint` and the session bindings it has nowhere to hold (the trial, the control point, the
#: claim type, the artifact subject, the cited intakes and conflict resolutions) are added beside
#: it. The wrap also refines the grain: the frozen shape is per-*test case*, so
#: `control_point_index` and `control_point` are what make one record per control point rather than
#: one per case.
#: Declared in the task that creates the file, for the reason every session schema above is.
#: M3C task 5 adds `comparison-record.schema.json`: one run of the architecture oracle inside a
#: session, carrying the comparator's result document whole. M3C task 9 adds the published report's two
#: documents: `assessment-report.schema.json`, frozen at Release 0.1, and `report-record.schema.json`.
EXPECTED_SESSION_SCHEMAS = {
    "assessment-session.schema.json",
    "participant-register.schema.json",
    "session-declaration.schema.json",
    "trial-execution-record.schema.json",
    "evidence-intake-record.schema.json",
    "input-checkpoint-record.schema.json",
    "checkpoint-record.schema.json",
    "evidence-resolution-record.schema.json",
    "gate-execution-record.schema.json",
    "comparison-record.schema.json",
    "assessment-report.schema.json",
    "report-record.schema.json",
}

#: The compare package's `__init__.py` markers, and nothing else -- the counterpart of
#: `EXPECTED_ARXML_PACKAGE_MARKERS`, existing for the same reason: an inventory guard that filters
#: markers and a source-scan guard that reads them disagree about markers on purpose, and one shared
#: set would break whichever guard it was not shaped for. Grown by task 2.
EXPECTED_COMPARE_PACKAGE_MARKERS = {
    "tools/assessment/compare/__init__.py",
}


def expected_arxml_fixtures_matching(suffix: str) -> set[str]:
    """The declared arxml fixtures whose path ends in `suffix`.

    The M2a/M2b2/M2c2 fixture-inventory guards scan `fixtures/**/*.yaml` specifically, because every
    fixture that existed when they were written was YAML. This package's arxml fixtures are not: the
    hostile documents are `.arxml`, the closure fixtures `.xsd`, the single-document conformance
    fixtures `.json` and only the record fixtures `.yaml`. Handing those guards the whole delta set
    would make their exact-equality assertion unsatisfiable, and relaxing them to a subset check
    would give up the drift detection they exist for -- so the delta is filtered to the extension
    each guard actually scans, in one place rather than three.
    """
    return {path for path in EXPECTED_ARXML_FIXTURES if path.endswith(suffix)}


def expected_protocol_schema_members() -> set[str]:
    """`EXPECTED_PROTOCOL_SCHEMAS` as the member names a built wheel must carry."""
    return {f"{PROTOCOL_PACKAGE_PATH}/schemas/{name}" for name in EXPECTED_PROTOCOL_SCHEMAS}


def expected_protocol_fixture_members() -> set[str]:
    """`EXPECTED_PROTOCOL_FIXTURES` as the member names a built wheel must carry."""
    return {f"{PROTOCOL_PACKAGE_PATH}/{path}" for path in EXPECTED_PROTOCOL_FIXTURES}


def build_wheel(dest_dir: Path) -> Path:
    """Build a real wheel of the checkout into `dest_dir`, with the `pip` command that the plan and
    this repo's CI/README dev-setup use, and return the built `.whl` path.

    Bounded by `WHEEL_BUILD_TIMEOUT_SECONDS` so a stalled `pip` fails the test instead of hanging
    the run indefinitely.
    """
    options = ("--no-deps", "--no-build-isolation", "-w", str(dest_dir))
    return _build("wheel", ("-m", "pip", "wheel", ".", *options), dest_dir, "*.whl")


def build_sdist(dest_dir: Path) -> Path:
    """Build a real source distribution and return its path. `pip` has no command for it, so the
    backend that `pyproject.toml` names is asked itself."""
    code = "import sys; from setuptools import build_meta; build_meta.build_sdist(sys.argv[1])"
    return _build("sdist", ("-c", code, str(dest_dir)), dest_dir, "*.tar.gz")


#: What a build does not get to see: the history, the caches, the environments and the working files
#: of tools. Everything else is copied, also what git ignores. A build takes files that an earlier
#: one left in `build/` or named in `*.egg-info/`, and the packaging tests must see that it does.
NOT_COPIED = (
    ".git",
    ".claude",
    ".venv",
    "venv",
    "node_modules",
    ".vscode-test",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
)


def _build(kind: str, arguments: tuple[str, ...], dest_dir: Path, pattern: str) -> Path:
    """Run one build in a temporary copy of the checkout. The backend writes into the directory it
    builds from, for example a second copy of the code, and a test that reads the checkout in a
    parallel process must not see that. Builds share no directory, so they need no lock."""
    with tempfile.TemporaryDirectory(prefix="xavet-build-") as temporary:
        copy = Path(temporary) / "checkout"
        shutil.copytree(
            REPO_ROOT,
            copy,
            ignore=shutil.ignore_patterns(*NOT_COPIED),
            ignore_dangling_symlinks=True,
        )
        result = subprocess.run(
            [sys.executable, *arguments],
            cwd=copy,
            capture_output=True,
            text=True,
            timeout=WHEEL_BUILD_TIMEOUT_SECONDS,
            check=False,
        )
    assert result.returncode == 0, (
        f"{kind} build failed (exit {result.returncode})\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )
    built = sorted(dest_dir.glob(pattern))
    assert len(built) == 1, f"expected exactly one built {kind}, found: {built}"
    return built[0]
