"""Shared `sut_layer`/`operation`/`input_class` vocabulary snapshot for tests that need the full
enum as a Python literal.

`test_applicability_matrix.py` (M2a Task 1), `test_reference_selection_rules.py` (M2b1 Task 1),
`test_m2b1_acceptance.py` (M2b1 Task 6), and `test_test_generation_rules.py` (M2c1 Task 1) each
independently re-derive membership/completeness checks against `vocabulary.yaml`'s
`sut_layer`/`operation`/`input_class` `$defs` enums and need the member sets as plain Python
literals to build fixtures and completeness oracles from. This module is the single source of
truth for that literal snapshot, following the same deduplication precedent as
`_wheel_inventory.py`/`_schema_walk.py`.

Deliberately a hand-copied literal, not loaded from `vocabulary.yaml` at import time: these tests'
whole point is to catch a vocabulary/catalog drift, so the oracle must not silently track a
vocabulary change committed without updating callers. `test_vocabulary.py` carries its own
independent hardcoded copy of the same member sets (`EXPECTED_CONCEPTS`) for the same reason and
is not a consumer of this module.
"""

from __future__ import annotations

VALID_SUT_LAYERS = {
    "requirements",
    "architecture",
    "behavior",
    "implementation",
    "verification",
    "traceability",
    "configuration",
}

VALID_OPERATIONS = {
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
}

VALID_INPUT_CLASSES = {
    "normal",
    "negative",
    "adversarial",
    "mutation",
}

#: All 77 `(layer, operation)` pairs the vocabulary allows (7 `sut_layer` x 11 `operation`
#: members) -- the completeness oracle shared by `test_reference_selection_rules.py` and
#: `test_m2b1_acceptance.py`.
ALL_LAYER_OPERATION_PAIRS = {
    (layer, operation) for layer in VALID_SUT_LAYERS for operation in VALID_OPERATIONS
}

#: All 44 `(operation, input_class)` pairs the vocabulary allows (11 `operation` x 4
#: `input_class` members) -- the completeness oracle for `test-generation-rules.yaml`'s total
#: lookup (R10), shared by `test_test_generation_rules.py` and `test_m2c1_acceptance.py`.
ALL_OPERATION_INPUT_CLASS_PAIRS = {
    (operation, input_class)
    for operation in VALID_OPERATIONS
    for input_class in VALID_INPUT_CLASSES
}
