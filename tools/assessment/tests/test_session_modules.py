"""The import order of the modules an assessment session is built from.

`assessment_session.py`, `session_service.py`, `checkpoint_service.py` and `trial_service.py` were
split into modules of one job each. Two rules keep the parts apart, and both are read off the source
here:

1. A module imports only modules **below** it in :data:`IMPORT_ORDER`. Python resolves a cycle as a
   half-initialized module, which fails far from the import that caused it.
2. A module is imported **whole**, and its names are reached through it. A name bound by
   `from session_manifest import _load_layout` is a second reference that a `monkeypatch.setattr` on
   the module does not reach, so a test that patches it would pass for nothing.
"""

from __future__ import annotations

import importlib
import itertools
from pathlib import Path

import pytest

from tools.assessment.tests import _wheel_inventory, _workbench_fixtures

PACKAGE = "tools.assessment.workbench"
WORKBENCH_DIR = Path(__file__).resolve().parents[1] / "workbench"

#: One service for each kind of record a checkpoint verb writes. None needs another: what two of
#: them share is in `checkpoint_records` or `checkpoint_rules`.
RECORDING_SERVICES = (
    "input_checkpoint_service",
    "checkpoint_service",
    "resolution_service",
    "gate_service",
)

#: Lowest first. Modules that share a line do not import each other.
IMPORT_ORDER = (
    ("assessment_session",),
    ("session_manifest",),
    ("session_commit",),
    ("bound_plan", "participant_register", "session_declarations", "published_report"),
    ("session_comparisons", "trial_records"),
    # The readers of the checkpoint records import no service, and not `trial_service` either.
    ("checkpoint_records", "trial_service"),
    # The three verbs of the declaring phase stand above the readers and import no service above
    # `trial_service`.
    ("evidence_service", "session_service", "participant_service", "declaration_service"),
    ("checkpoint_rules",),
    RECORDING_SERVICES,
    ("checkpoint_view_service",),
    ("report_assembly",),
    ("session_diagnostics",),
    ("session_inspection", "session_close_checks"),
    ("session_close_service", "session_view_service", "session_repair_service"),
    ("report_service",),
)

RANK = {name: rank for rank, names in enumerate(IMPORT_ORDER) for name in names}


def _violations(name: str, source: str) -> list[str]:
    """What the module `name`, with this source, imports against the two rules."""
    found = []
    for other, names in _workbench_fixtures.workbench_imports(source):
        if other not in RANK:
            continue
        if names:
            found.append(f"{name} imports {', '.join(names)} out of {other}")
        elif RANK[other] >= RANK[name]:
            found.append(f"{name} imports {other}, which is not below it")
    return found


def _source(name: str) -> str:
    return (WORKBENCH_DIR / f"{name}.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", RANK)
def test_a_session_module_imports_only_whole_modules_below_it(name):
    assert _violations(name, _source(name)) == []


@pytest.mark.parametrize(
    "planted, expected",
    [
        (
            "from tools.assessment.workbench import session_view_service",
            "trial_service imports session_view_service, which is not below it",
        ),
        (
            "import tools.assessment.workbench.checkpoint_service",
            "trial_service imports checkpoint_service, which is not below it",
        ),
        (
            "from . import evidence_service",
            "trial_service imports evidence_service, which is not below it",
        ),
        (
            "def late():\n    from tools.assessment.workbench import report_service",
            "trial_service imports report_service, which is not below it",
        ),
        (
            "from tools.assessment.workbench.session_manifest import (\n    _load_layout,\n)",
            "trial_service imports _load_layout out of session_manifest",
        ),
        (
            "from .bound_plan import bound_test_cases",
            "trial_service imports bound_test_cases out of bound_plan",
        ),
    ],
    ids=["upward", "dotted", "relative", "inside a function", "a name", "a name, relative"],
)
def test_a_planted_import_against_the_rules_is_found(planted, expected):
    assert _violations("trial_service", f"{_source('trial_service')}\n{planted}\n") == [expected]


def test_a_module_does_not_import_its_neighbour():
    planted = f"{_source('bound_plan')}\nfrom {PACKAGE} import participant_register\n"

    assert _violations("bound_plan", planted) == [
        "bound_plan imports participant_register, which is not below it"
    ]


@pytest.mark.parametrize(
    "module, above",
    [
        ("checkpoint_records", "trial_service"),
        ("checkpoint_records", "evidence_service"),
        ("checkpoint_records", "checkpoint_rules"),
        ("evidence_service", "checkpoint_rules"),
        ("checkpoint_records", "input_checkpoint_service"),
        ("checkpoint_rules", "checkpoint_service"),
        *itertools.permutations(RECORDING_SERVICES, 2),
        *((service, "checkpoint_view_service") for service in RECORDING_SERVICES),
        ("checkpoint_view_service", "report_assembly"),
    ],
)
def test_the_checkpoint_modules_keep_their_order(module, above):
    planted = f"{_source(module)}\nfrom {PACKAGE} import {above}\n"

    assert _violations(module, planted) == [f"{module} imports {above}, which is not below it"]


@pytest.mark.parametrize(
    "module, above",
    [
        ("trial_records", "trial_service"),
        ("trial_records", "evidence_service"),
        ("trial_records", "checkpoint_service"),
        ("session_comparisons", "trial_records"),
    ],
)
def test_the_trial_readers_keep_their_place(module, above):
    planted = f"{_source(module)}\nfrom {PACKAGE} import {above}\n"

    assert _violations(module, planted) == [f"{module} imports {above}, which is not below it"]


def test_the_checkpoint_readers_do_not_import_the_trial_readers(monkeypatch):
    # The order alone would allow it: `trial_records` is below `trial_service`, which shares a line
    # with `checkpoint_records`. While the trial readers were in `trial_service`, that line forbade
    # it.
    monkeypatch.setitem(RANK, "trial_records", RANK["checkpoint_records"])
    source = _source("checkpoint_records")

    assert _violations("checkpoint_records", source) == []
    planted = f"{source}\nfrom {PACKAGE} import trial_records\n"
    assert _violations("checkpoint_records", planted) == [
        "checkpoint_records imports trial_records, which is not below it"
    ]


def test_the_order_names_every_session_module():
    # A module that is in the packaging inventory and not in the order would be under neither rule.
    # `layout` is below the session and serves the workspace too; `comparison_service` has its own
    # guard in `test_comparison_service.py`.
    prefix = "tools/assessment/workbench/"
    declared = {
        path[len(prefix) : -len(".py")]
        for path in _wheel_inventory.EXPECTED_SESSION_MODULES
        if not path.startswith(prefix + "cli/")
    }

    assert set(RANK) == declared - {"layout", "comparison_service"}
    assert len(RANK) == sum(len(names) for names in IMPORT_ORDER)


def test_the_shared_lists_of_session_services_name_modules_that_exist():
    # The import guards of several test files forbid these names. A misspelled one would forbid
    # nothing.
    families = _workbench_fixtures.SESSION_SERVICE_FAMILY, _workbench_fixtures.CHECKPOINT_FAMILY
    assert [len(set(family)) for family in families] == [9, 7]
    for name in (*families[0], *families[1]):
        assert name in RANK
        assert importlib.import_module(f"{PACKAGE}.{name}").__name__ == f"{PACKAGE}.{name}"
