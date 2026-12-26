"""EPB integration tests for `select_scoped_facts`.

Unlike `test_reference_selector.py` (synthetic mini-manifests, per the
reference-neutrality discipline), this module deliberately runs the full,
real pipeline -- `scope_resolver.resolve_scope(profile)` ->
`reference_selector.select_scoped_facts(scope, manifest, rpc)` (`rules=None`,
the committed `reference-selection-rules.yaml`) -- against the real,
committed EPB `fact-manifest.yaml`/`reference-project-contract.yaml` and each
of the four schema-valid SUT profile fixtures under
`tools/assessment/fixtures/sut-profiles/` (`unknown-value.yaml` is excluded:
schema-invalid by design, per M2a's established convention -- it never
reaches `resolve_scope` in the real pipeline).

`g0-chat-only` claims only `behavior: [generate]`; the EPB manifest has zero
`expected-output` facts under the `behavior` layer (verified directly), so
its oracle set is legitimately empty -- "oracle set non-empty where oracles
exist" is checked per-profile against what the manifest actually has for the
layers that profile claims, not asserted unconditionally for every fixture.
"""

from __future__ import annotations

import pytest

from tools.assessment.tests import _epb_selection
from tools.assessment.tests._epb_selection import SUT_PROFILE_NAMES

# `epb_rpc`/`epb_manifest` fixtures come from `conftest.py` (shared with
# `test_m2b1_acceptance.py`); the rest of this scaffolding -- including the shared `assert_*`
# bodies below -- comes from `_epb_selection.py` (deduplicated in code review -- see that
# module's docstring). Each `test_*` function here keeps this module's own name/docstring/
# parametrization; only the assertion body is shared with `test_m2b1_acceptance.py`.


# --------------------------------------------------------------------------
# "zero blocking_issues on the well-formed EPB reference" -- for all four
# profiles, since the EPB reference itself is well-formed regardless of
# which claims are made against it.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_zero_blocking_issues_on_the_well_formed_epb_reference(name, epb_manifest, epb_rpc):
    _epb_selection.assert_zero_blocking_issues(name, epb_manifest, epb_rpc)


# --------------------------------------------------------------------------
# "oracle set non-empty where oracles exist"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_oracle_set_non_empty_where_the_claimed_layers_have_epb_oracles(
    name, epb_manifest, epb_rpc
):
    _epb_selection.assert_oracle_set_non_empty_where_claimed_layers_have_oracles(
        name, epb_manifest, epb_rpc
    )


# --------------------------------------------------------------------------
# "hold-back holds" -- no expected-output fact ever appears in input_facts,
# and no input fact ever appears in held_back_oracle_facts.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_hold_back_invariant_holds(name, epb_manifest, epb_rpc):
    _epb_selection.assert_hold_back_invariant(name, epb_manifest, epb_rpc)


# --------------------------------------------------------------------------
# "architecture-only != incomplete-profile" -- both claim the `architecture`
# layer but with different operations (create+edit vs. edit+generate+
# validate), so the two must select different fact sets, not merely a
# different `selection_basis`.
# --------------------------------------------------------------------------


def test_architecture_only_differs_from_incomplete_profile(epb_manifest, epb_rpc):
    _epb_selection.assert_architecture_only_differs_from_incomplete_profile(epb_manifest, epb_rpc)


# --------------------------------------------------------------------------
# "every oracle has >=1 capability"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_every_held_back_oracle_has_at_least_one_comparing_capability(name, epb_manifest, epb_rpc):
    _epb_selection.assert_every_held_back_oracle_has_a_comparing_capability(
        name, epb_manifest, epb_rpc
    )


# --------------------------------------------------------------------------
# "deterministic across two runs"
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", SUT_PROFILE_NAMES)
def test_selection_is_deterministic_across_two_runs(name, epb_manifest, epb_rpc):
    _epb_selection.assert_selection_is_deterministic_across_two_runs(name, epb_manifest, epb_rpc)
