"""The oracle behind the real producers, and the seeded-defect fixtures with the known-good bundle.

`test_compare_oracle.py` drives the oracle from values a test wrote. Here one integration test runs
the real producers end to end, so the shapes cannot drift apart while both remain green. The rest
drives the oracle from committed ARXML documents through the whole pipeline, which is the only place
the claim "this defect produces this finding" can actually be made. Three things about the seeded
tests are decisions rather than mechanics:

* **Every seeded bundle carries a schema-validation record, the known-good one included.**
  `compare` refuses without a digest-matched record rather than comparing, so a fixture without one
  would refuse instead of exhibiting its defect and its test would pass for the wrong reason. The
  records are hand-authored with pinned digests, and a test asserts each digest is still the
  fixture's own bytes -- without it, editing a fixture would silently turn every seeded test into a
  refusal.
* **Every seeded fixture therefore expects a `validation-not-clean` finding**, because the licensed
  schema is gitignored and CI resolves none. It is part of each fixture's expected set rather than
  one of "the others", and it is appended by the harness rather than typed into each row, so no row
  can forget it.
* **"And no others" is an exact-sequence assertion**, kind and identity in emission order, plus the
  field or reason each finding names. Two of the seeded defects necessarily produce a *second*
  finding, and both are consequences of the seeded change rather than accidents of the fixture: a
  removed port also changes what its component says about itself, and a reference into a key the
  document never defines is both dangling (read alone) and uncomparable as an identity (read
  against the reference). Those rows are stated, so a fixture that started producing a third
  finding fails.
"""

from __future__ import annotations

import pytest
import yaml

from tools.assessment.arxml import candidate as candidate_module
from tools.assessment.arxml import loading
from tools.assessment.arxml import record as record_module
from tools.assessment.compare import comparison, consistency, diff, identity, oracle
from tools.assessment.compare import expected as expected_module
from tools.assessment.tests import _arxml_doubles, _wheel_inventory
from tools.assessment.tests._oracle_inputs import (
    ASSESSMENT_DIR,
    CANDIDATE_KEYS,
    CAPABILITY,
    EXPECTED_KEYS,
    FIXTURE_DIR,
    KNOWN_GOOD,
    PORT,
    RIGHT_IN,
    SAME_NAMED_PORTS_MAP,
    SCHEMA_NAME,
    SEEDED_DIR,
    SEEDED_EXPECTATIONS,
    SEEDED_FAMILIES,
    SEEDED_MAP,
    SEEDED_RECORD_DIR,
    SEEDED_TEST_CASE,
    _blocked_validation,
    _defect,
    _policy,
    _run_seeded,
    _seeded_bundle,
    _seeded_fact,
    _seeded_policy,
    _seeded_reference,
)

# --------------------------------------------------------------------------
# One integration pass through the real producers.
# --------------------------------------------------------------------------


def test_the_real_producers_shapes_reach_the_oracle_unchanged():
    """`test_compare_oracle.py` builds each `Difference` and `CandidateConsistency` by hand, which is
    what keeps each failure attributable to one module. This is the test that stops the two halves
    from drifting apart while both stay green: the real `compute_difference` and `check_candidate`,
    over a real projection and a real map, through the same oracle."""
    candidate = {
        "schema_version": "1",
        "entities": {
            "ports": {
                CANDIDATE_KEYS[PORT]: {
                    "short_name": "EpbSwitchPos",
                    "direction": "provided",
                    "interface_key": None,
                    "owner_key": None,
                }
            }
        },
        "unknown_entities": {},
        "duplicate_entities": [],
        "defects": [_defect()],
    }
    expected = expected_module.ExpectedProjection(
        reference_id="epb",
        reference_version="1.0.0",
        capability_id=CAPABILITY,
        fact_kind="arxml-graph-entity",
        entities={
            PORT: expected_module.ExpectedEntity(
                canonical_id=PORT,
                collection="ports",
                expected_key=EXPECTED_KEYS[PORT],
                source="authored",
                record={
                    "short_name": "EpbSwitchPos",
                    "direction": "required",
                    "interface_key": None,
                    "owner_key": None,
                },
            )
        },
        defects=(),
        unjoined_facts=(),
        dropped_keys=(),
        unknown_tags={},
    )
    identity_map = identity.build_identity_map(
        {
            "schema_version": "1",
            "reference_id": "epb",
            "reference_version": "1.0.0",
            "capability_id": CAPABILITY,
            "entries": {PORT: CANDIDATE_KEYS[PORT]},
        },
        capability_id=CAPABILITY,
    )

    difference = diff.compute_difference(
        expected=expected, candidate=candidate, identity_map=identity_map
    )
    checked = consistency.check_candidate(candidate, identity_map=identity_map)
    drafts = oracle.produce_findings(
        difference=difference,
        consistency=checked,
        candidate=candidate,
        unmapped_canonical_ids=(),
        validation=_blocked_validation(),
        policy=_policy(),
    )

    assert oracle.emitted_kinds(drafts) == (
        oracle.KIND_FIELD_MISMATCH,
        oracle.KIND_CANDIDATE_REPAIR,
        oracle.KIND_VALIDATION_NOT_CLEAN,
    )
    mismatch = next(d for d in drafts if d.kind == oracle.KIND_FIELD_MISMATCH)
    assert "`direction`" in mismatch.draft.description


# --------------------------------------------------------------------------
# The seeded-defect fixtures and the known-good bundle (Task 8).
# --------------------------------------------------------------------------

LEFT_IN = _seeded_fact("port/authored/Left/In")

#: The one key the committed `forbidden-extra-entity` fixture declares that no fact names and
#: nothing matched accounts for: a vendor interface, in a modelled collection. Every seeded run
#: is driven under `forbid` with **no** allow-list -- the strictest policy the plan generator emits
#: -- and is clean there for the known-good bundles, because the packages and the data elements the
#: candidates also declare are `unknown_entities` the difference accounts for (M3C-0: containers of
#: matched keys, content of matched interfaces). Until that calibration a seeded comparison had to
#: name those six keys in its allow-list to be clean at all, which was the finding. This list is
#: consumed only by `test_the_allow_list_is_inert_under_forbid_on_a_committed_bundle`, which drives
#: the same document under `allow-listed` naming it and under `forbid` ignoring it.
SEEDED_ALLOW_LIST = ("/Sut/Signals/VendorIf",)


def _expected_results(stem: str):
    """The rows for `stem`, plus the one every bundle necessarily carries.

    `validation-not-clean` is appended here rather than written into eight rows: the licensed schema
    is gitignored and CI resolves none, so every seeded record reports `blocked` and every seeded
    comparison reports it. Appending it is what keeps it *expected* rather than counted as one of
    "the others" -- and what stops a row from forgetting it.
    """
    return SEEDED_EXPECTATIONS[stem] + (
        (oracle.KIND_VALIDATION_NOT_CLEAN, f"{stem}.arxml", "blocked"),
    )


def _observed_results(run: comparison.ComparisonRun):
    """Each result as `(kind, identity, rest)`.

    The identity is the leading term of the description, which is where a comparison finding's
    `canonical_id` or candidate key lives -- `finding.schema.json`'s `scope_entry` admits only
    `use_case_id`/`layer`/`operation` and is closed, so there is no other home for it. Split on
    ": " rather than ":", because a `canonical_id` is full of colons and none of them is followed by
    a space.
    """
    return tuple(
        (entry["kind"],) + tuple(entry["finding"]["description"].split(": ", 1))
        for entry in run.results
    )


@pytest.mark.parametrize("stem", sorted(SEEDED_EXPECTATIONS))
def test_each_seeded_fixture_produces_its_predefined_findings_and_no_others(stem, tmp_path):
    """The exit condition's own sentence, asserted as an exact sequence rather than a containment.

    A fixture firing three findings by accident is not counted as passing, so kind *and* identity
    are compared in emission order and the count comes out of the comparison. The third element of
    each row -- the field or the target the finding names -- is asserted separately, because "a
    field-mismatch on this entity" is satisfied by a finding about the wrong field.
    """
    run = _run_seeded(tmp_path, stem)
    observed = _observed_results(run)
    expected = _expected_results(stem)

    assert [row[:2] for row in observed] == [row[:2] for row in expected]
    for (_, _, detail), (_, _, text) in zip(expected, observed):
        assert detail in text, text


@pytest.mark.parametrize("family", SEEDED_FAMILIES, ids=lambda family: family.known_good)
def test_the_known_good_bundle_compares_clean(family, tmp_path):
    """Nothing at all beyond the finding its blocked record necessarily carries.

    Stated on its own as well as through `SEEDED_EXPECTATIONS`, because it is the assertion the others
    depend on: a comparator that fired on everything would satisfy every "produces its predefined
    finding" test that used containment, and would fail only here. For the second family it is
    also the statement that two same-named port pairs under two owners are four matched ports and
    no collision.
    """
    run = _run_seeded(tmp_path, family.known_good)

    assert run.kinds == (oracle.KIND_VALIDATION_NOT_CLEAN,)
    assert len(run.results) == 1


def test_a_wrong_direction_on_one_of_two_same_named_ports_is_reported_against_its_owner(tmp_path):
    """The seeded end-to-end case for owner-qualified identity, asserted on its own as well as
    through the table: exactly one direction finding, its `canonical_id` the owner-qualified
    `port/authored/Right/In`, and nothing whatever against `Left/In`. A comparator keyed on the
    bare name would collapse the pair and either miss the defect or report it against whichever
    `In` it saw first."""
    run = _run_seeded(tmp_path, "same-named-ports-wrong-direction")
    observed = _observed_results(run)
    direction = [row for row in observed if row[0] == oracle.KIND_FIELD_MISMATCH]

    assert len(direction) == 1
    assert direction[0][1] == RIGHT_IN
    assert "`direction`" in direction[0][2]
    assert RIGHT_IN.endswith("port/authored/Right/In")
    assert not any(LEFT_IN in entry["finding"]["description"] for entry in run.results)
    assert run.kinds == (oracle.KIND_FIELD_MISMATCH, oracle.KIND_VALIDATION_NOT_CLEAN)


def test_the_seeded_directory_holds_every_declared_document_and_nothing_else():
    """The directory *is* the inventory, and every document in it is classified: the reference, the
    known-good candidate, a named defect, or the case the exit condition does not name. A fixture
    that arrived unclassified would be swept by no assertion here and would prove nothing while
    looking like coverage."""
    declared = {
        name.rsplit("/", 1)[1]
        for name in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        if name.startswith("fixtures/arxml/seeded/")
    }
    classified = {
        name
        for family in SEEDED_FAMILIES
        for name in (family.reference, *(f"{stem}.arxml" for stem in family.stems))
    }
    stems = [stem for family in SEEDED_FAMILIES for stem in family.stems]

    assert {path.name for path in SEEDED_DIR.glob("*.arxml")} == declared
    assert declared == classified
    assert len(stems) == len(set(stems)), "a stem classified in two families"
    assert set(SEEDED_EXPECTATIONS) == set(stems)


def test_every_seeded_document_carries_the_project_authored_header():
    """The convention every committed `.arxml` in this tree keeps: a leading comment saying the file
    was written for this repository and checked against the official schema, so no reader has to
    wonder whether a licensed artifact was copied in."""
    for path in sorted(SEEDED_DIR.glob("*.arxml")):
        head = path.read_text(encoding="utf-8").split("-->", 1)[0]
        assert "XAVET project-authored" in head, path.name
        assert "AUTOSAR R22-11" in head, path.name


def test_no_seeded_candidate_needs_repairing():
    """Every seeded candidate uses fully-qualified references and plain identifiers, so the reader
    repairs nothing and `candidate-repair` appears in no row of `SEEDED_EXPECTATIONS`.

    Asserted rather than left implicit: `defects` becomes a finding whether or not the entity it
    names matched anything, so a fixture that acquired one repair would acquire one finding, and
    "and no others" would fail somewhere far from the edit that caused it. It is also why the
    known-good bundle is deliberately not shaped like the EPB reference, whose own style would emit
    dozens of these.
    """
    for path in sorted(SEEDED_DIR.glob("*.arxml")):
        assert candidate_module.read_projection(path)["defects"] == [], path.name


def test_every_seeded_candidate_has_a_record_and_the_reference_has_none():
    """`compare` requires a digest-matched record for the document it is pointed at and refuses
    without one, so a seeded fixture missing its record would refuse rather than compare and its
    test would pass for the wrong reason. The reference is never that document."""
    records = {path.name[: -len(".record.yaml")] for path in SEEDED_RECORD_DIR.glob("*.yaml")}

    assert records == set(SEEDED_EXPECTATIONS)
    for family in SEEDED_FAMILIES:
        assert not (SEEDED_RECORD_DIR / family.reference.replace(".arxml", ".record.yaml")).exists()


@pytest.mark.parametrize("stem", sorted(SEEDED_EXPECTATIONS))
def test_every_seeded_record_pins_the_digest_of_the_document_it_names(stem):
    """The assertion the whole seeded suite rests on.

    The records are hand-authored, because the official schema is licensed and operator-local and no
    `valid` record for a project-authored fixture can be produced without it. A hand-authored digest
    that stopped matching would turn every seeded test into a *refusal* rather than a failure about
    the defect, and the refusal is what an operator would then have to debug.

    `blocked` with `schema-unavailable` is asserted here too, and it is what a schema-less run
    genuinely produces: `xavet arxml validate` with no schema directory blocks every document for
    that reason, and the record schema states `schema: null` if and only if every document is
    blocked for it. (The plan's checkbox says `validator-unavailable`; that reason keeps its schema
    block, which no machine without a copy of the licensed files can make. See the Task 8 deviation
    note in the plan.)
    """
    document = yaml.safe_load((SEEDED_RECORD_DIR / f"{stem}.record.yaml").read_text("utf-8"))
    record_module.validate_record(document)

    assert set(document["documents"]) == {f"{stem}.arxml"}
    entry = document["documents"][f"{stem}.arxml"]
    assert entry["document_digest"] == loading.document_digest(SEEDED_DIR / f"{stem}.arxml")
    assert (entry["outcome"], entry["reason"]) == ("blocked", "schema-unavailable")
    assert document["schema"] is None and document["validator"] is None


def test_a_fixture_edited_without_its_record_refuses_rather_than_compares(tmp_path):
    """The non-vacuity of the test above, driven rather than asserted: the pinned digest is what
    makes a seeded comparison a statement about the committed bytes."""
    work = _seeded_bundle(tmp_path, KNOWN_GOOD)
    contract = _seeded_reference(tmp_path)
    candidate_path = work / f"{KNOWN_GOOD}.arxml"
    candidate_path.write_text(
        candidate_path.read_text("utf-8").replace("<SHORT-NAME>Ctrl", "<SHORT-NAME>Ctrl2"), "utf-8"
    )

    with pytest.raises(comparison.ComparisonError) as refusal:
        comparison.compare_documents(
            candidate=candidate_path,
            contract=contract,
            identity_map=SEEDED_MAP,
            validation_record=work / f"{KNOWN_GOOD}.record.yaml",
            policy=_seeded_policy(work / "policy.yaml"),
            detected_at="2026-08-21T00:00:00Z",
        )

    assert refusal.value.reason == comparison.REASON_CANDIDATE_DIGEST_MISMATCH


@pytest.mark.parametrize("family", SEEDED_FAMILIES, ids=lambda family: family.identity_map.name)
def test_the_seeded_map_validates_and_binds_every_seeded_fact(family):
    """One map per family, so that each fixture is a statement about its **document**.

    That matters most for `identity-mismatch`: `identity-collision` is a condition of the candidate,
    and this is the same map the known-good bundle compares clean under -- so a reader cannot
    suspect the collision was authored into the map. It is validated against the committed identity
    map schema here rather than only loaded, since the seeded directory is outside the `valid/` and
    `invalid/` sweep Task 1's suite runs. For the second family, "every fact" is the four
    owner-qualified port ids beside the two components and the interface.
    """
    document = yaml.safe_load(family.identity_map.read_text("utf-8"))
    validator = _arxml_doubles.schema_validator(
        ASSESSMENT_DIR / "schemas" / "architecture-identity-map.schema.json"
    )

    assert _arxml_doubles.all_errors(validator, document) == []
    assert set(document["entries"]) == {_seeded_fact(key) for key in family.local_keys}
    assert document["capability_id"] == CAPABILITY


def test_the_same_named_ports_map_binds_every_fact_of_its_reference(tmp_path):
    """Driven through the join rather than read off the map: the synthetic reference's coverage
    check reports no shortfall and no unmapped id, so every fact the reference declares -- the
    four ports under two owners included -- is bound, and `Left/In` and `Right/In` are two facts
    bound to two keys rather than one fact bound twice."""
    run = _run_seeded(tmp_path, "same-named-ports-known-good")
    document = yaml.safe_load(SAME_NAMED_PORTS_MAP.read_text("utf-8"))

    assert oracle.KIND_UNMAPPED_CANONICAL_ID not in run.kinds
    assert oracle.KIND_MISSING_REQUIRED_ENTITY not in run.kinds
    assert document["entries"][LEFT_IN] == "/Sut/Application/Left/In"
    assert document["entries"][RIGHT_IN] == "/Sut/Application/Right/In"
    assert len(set(document["entries"].values())) == len(document["entries"])


def _unexpected_identities(run):
    return {
        identity_
        for kind, identity_, _ in _observed_results(run)
        if kind == oracle.KIND_UNEXPECTED_ENTITY
    }


@pytest.mark.parametrize("family", SEEDED_FAMILIES, ids=lambda family: family.known_good)
def test_the_seeded_known_good_is_clean_under_forbid_with_no_allow_list(family, tmp_path):
    """The calibration's sentence, on the seeded families: a known-good candidate compares clean
    under the strictest policy the plan generator emits, with no allow-list at all.

    Non-vacuous on two counts. The policy the run was driven under is read back from the file it
    was written to, so a helper that quietly defaulted to `allow-listed` would fail here; and the
    document does declare `unknown_entities` -- its packages, and its data elements where it has
    any -- so the cleanliness is the difference's accounting of them and not their absence.
    Until M3C-0 this comparison reported every one of them.
    """
    run = _run_seeded(tmp_path, family.known_good)
    policy = yaml.safe_load(run.policy.read_text("utf-8"))
    projection = candidate_module.read_projection(SEEDED_DIR / f"{family.known_good}.arxml")

    assert run.kinds == (oracle.KIND_VALIDATION_NOT_CLEAN,)
    assert policy["test_cases"][SEEDED_TEST_CASE] == {
        "unexpected_entity_policy": oracle.POLICY_FORBID,
        "allow_list": [],
    }
    assert set(projection["unknown_entities"]) >= {"/Sut", "/Sut/Application", "/Sut/Signals"}


def test_the_allow_list_is_inert_under_forbid_on_a_committed_bundle(tmp_path):
    """The policy triple, driven through the pipeline rather than over a hand-built difference.

    The committed `forbidden-extra-entity` fixture declares exactly one entity nothing accounts
    for, a vendor interface. Under `allow-listed` naming it, nothing is unexpected; under `forbid`
    with the same allow-list, it is reported anyway, because under `forbid` the allow-list is
    consulted by nobody. Consulting one there would silently weaken the strictest policy there is.
    The bare `forbid` row -- exactly that key, no allow-list -- is `SEEDED_EXPECTATIONS`' own.
    """
    allow_listed = _run_seeded(
        tmp_path / "allowed",
        "forbidden-extra-entity",
        unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
        allow_list=SEEDED_ALLOW_LIST,
    )
    forbidden = _run_seeded(
        tmp_path / "forbidden",
        "forbidden-extra-entity",
        unexpected_entity_policy=oracle.POLICY_FORBID,
        allow_list=SEEDED_ALLOW_LIST,
    )

    assert _unexpected_identities(allow_listed) == set()
    assert _unexpected_identities(forbidden) == set(SEEDED_ALLOW_LIST)


#: The three keys `vendor-package.arxml` declares that nothing accounts for, in the order the
#: difference emits them -- `SEEDED_EXPECTATIONS`' row, read as identities.
VENDOR_PACKAGE_KEYS = tuple(identity_ for _, identity_, _ in SEEDED_EXPECTATIONS["vendor-package"])


def test_the_vendor_package_is_reported_under_every_policy_that_reports(tmp_path):
    """The mutant under all three policies, through the pipeline.

    `forbid` and `report-only` both report all three keys, in the same order, and differ only in
    the policy the description names -- the schema carries no severity for them to differ in.
    `allow-listed` naming exactly those three keys reports none of them and nothing else appears in
    their place: the accounting rule admitted the candidate's own packages and data elements before
    the policy was consulted, so what an allow-list has left to name is the vendor content alone.
    Naming only the package does **not** excuse what is inside it -- the allow-list is a set of
    keys, not of subtrees -- which is the assertion that keeps `report-only` and `allow-listed`
    from being a way to hide a vendor interface behind its package.
    """
    forbidden = _run_seeded(tmp_path / "forbid", "vendor-package")
    reported = _run_seeded(
        tmp_path / "report-only",
        "vendor-package",
        unexpected_entity_policy=oracle.POLICY_REPORT_ONLY,
    )
    allowed = _run_seeded(
        tmp_path / "allow-listed",
        "vendor-package",
        unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
        allow_list=VENDOR_PACKAGE_KEYS,
    )
    package_only = _run_seeded(
        tmp_path / "package-only",
        "vendor-package",
        unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
        allow_list=("/Vendor",),
    )

    def unexpected_in_order(run):
        return tuple(
            identity_
            for kind, identity_, _ in _observed_results(run)
            if kind == oracle.KIND_UNEXPECTED_ENTITY
        )

    assert unexpected_in_order(forbidden) == VENDOR_PACKAGE_KEYS
    assert unexpected_in_order(reported) == VENDOR_PACKAGE_KEYS
    assert all(
        f"unexpected_entity_policy: {oracle.POLICY_REPORT_ONLY}" in entry["finding"]["description"]
        for entry in reported.results
        if entry["kind"] == oracle.KIND_UNEXPECTED_ENTITY
    )
    assert allowed.kinds == (oracle.KIND_VALIDATION_NOT_CLEAN,)
    assert unexpected_in_order(package_only) == ("/Vendor/VendorIf", "/Vendor/VendorIf/Sig")


#: The three keys `vendor-unit.arxml` declares that nothing accounts for -- the vendor unit the
#: matched data type refers to and its two containers -- `SEEDED_EXPECTATIONS`' row, as identities.
VENDOR_UNIT_KEYS = tuple(
    identity_
    for kind, identity_, _ in SEEDED_EXPECTATIONS["vendor-unit"]
    if kind == oracle.KIND_UNEXPECTED_ENTITY
)


def test_a_referenced_vendor_unit_is_reported_under_every_policy_that_reports(tmp_path):
    """The review's mutant under all three policies, through the pipeline.

    `forbid` and `report-only` both report the unit and its two containers, in key order; a
    reference from a matched record is not what accounts for an `unknown` entity under a package
    nothing matched sits in. `allow-listed` naming the three keys waives the three
    `unexpected-entity` findings and **only** those: the re-binding of `SwitchType` to a unit the
    map does not bind stays reported as `unmapped-reference-target`, because an allow-list is a
    statement about which extra entities are permitted, not about what a matched entity may refer
    to. And an allow-list naming only the unit still reports its two containers -- keys, not
    subtrees, in either direction.
    """
    forbidden = _run_seeded(tmp_path / "forbid", "vendor-unit")
    reported = _run_seeded(
        tmp_path / "report-only", "vendor-unit", unexpected_entity_policy=oracle.POLICY_REPORT_ONLY
    )
    allowed = _run_seeded(
        tmp_path / "allow-listed",
        "vendor-unit",
        unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
        allow_list=VENDOR_UNIT_KEYS,
    )
    unit_only = _run_seeded(
        tmp_path / "unit-only",
        "vendor-unit",
        unexpected_entity_policy=oracle.POLICY_ALLOW_LISTED,
        allow_list=("/Vendor/Units/Evil",),
    )

    def unexpected_in_order(run):
        return tuple(
            identity_
            for kind, identity_, _ in _observed_results(run)
            if kind == oracle.KIND_UNEXPECTED_ENTITY
        )

    assert VENDOR_UNIT_KEYS == ("/Vendor", "/Vendor/Units", "/Vendor/Units/Evil")
    assert unexpected_in_order(forbidden) == VENDOR_UNIT_KEYS
    assert unexpected_in_order(reported) == VENDOR_UNIT_KEYS
    assert allowed.kinds == (
        oracle.KIND_UNMAPPED_REFERENCE_TARGET,
        oracle.KIND_VALIDATION_NOT_CLEAN,
    )
    assert unexpected_in_order(unit_only) == ("/Vendor", "/Vendor/Units")


def test_two_runs_over_a_seeded_bundle_produce_identical_results(tmp_path):
    """Determinism over committed inputs, with the clock injected. The seeded bundles are the only
    place in this suite where the whole pipeline reads real documents, so it is the only place the
    property can be claimed of the pipeline rather than of the oracle."""
    first = _run_seeded(tmp_path / "first", "identity-mismatch")
    second = _run_seeded(tmp_path / "second", "identity-mismatch")

    assert dict(first.result) == dict(second.result)


#: The record directory's prefix in the inventory. A seeded record is a *direct* child of it: the
#: known-good EPB export's record (M3C-0 task 8) lives in `comparison-records/epb/`, a
#: subdirectory, because it is not a seeded bundle and this suite asserts the seeded set exact.
SEEDED_RECORD_PREFIX = "fixtures/comparison-records/"


def _is_seeded_record(name: str) -> bool:
    return name.startswith(SEEDED_RECORD_PREFIX) and "/" not in name[len(SEEDED_RECORD_PREFIX) :]


def test_every_seeded_fixture_is_declared_in_the_delta_sets():
    """Same commit, and in the *arxml* deltas rather than in `EXPECTED_FIXTURE_FILES`, whose count
    several milestone acceptance suites assert against. Both directions: a fixture that exists
    undeclared travels in no wheel, and one declared without existing makes every sweep above
    quietly narrower. The on-disk side globs each directory's own files, so the declared side is
    narrowed the same way: the record directory's subdirectories hold records that are not
    seeded bundles and are swept by their own suite (`test_epb_candidate.py`)."""
    on_disk = {
        path.relative_to(ASSESSMENT_DIR).as_posix()
        for directory, pattern in (
            (SEEDED_DIR, "*.arxml"),
            (SEEDED_MAP.parent, "*.yaml"),
            (SEEDED_RECORD_DIR, "*.yaml"),
        )
        for path in directory.glob(pattern)
    }
    declared = {
        name
        for name in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        if name.startswith(("fixtures/arxml/seeded/", "fixtures/identity-map/seeded/"))
        or _is_seeded_record(name)
    }

    assert on_disk == declared
    assert not (declared & _wheel_inventory.EXPECTED_FIXTURE_FILES)


# --------------------------------------------------------------------------
# Declared in the same commit that adds them.
# --------------------------------------------------------------------------


def test_the_module_and_the_schema_are_declared_in_the_delta_sets():
    """A module reaches the wheel only by being declared in a delta set in the same commit, and a
    schema reaches it only through the *arxml* delta -- never `EXPECTED_SCHEMA_FILES`, whose count
    six milestone acceptance suites assert against."""
    assert "tools/assessment/compare/oracle.py" in _wheel_inventory.EXPECTED_COMPARE_MODULES
    assert "tools/assessment/compare/oracle.py" in _wheel_inventory.REQUIRED_MODULES
    assert SCHEMA_NAME in _wheel_inventory.EXPECTED_ARXML_SCHEMAS
    assert SCHEMA_NAME not in _wheel_inventory.EXPECTED_SCHEMA_FILES
    declared = sorted(FIXTURE_DIR.rglob("*.json"))
    assert declared
    for path in declared:
        relative = path.relative_to(ASSESSMENT_DIR).as_posix()
        assert relative in _wheel_inventory.EXPECTED_ARXML_FIXTURES
    assert {
        (ASSESSMENT_DIR / name)
        for name in _wheel_inventory.EXPECTED_ARXML_FIXTURES
        if name.startswith("fixtures/comparison-result/")
    } == set(declared)
