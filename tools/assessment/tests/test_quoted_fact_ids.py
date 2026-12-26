"""Every real EPB `arxml-graph-entity` id a test or an identity-map fixture spells exists in the
committed manifest.

The comparison suites and the identity-map fixtures quote real EPB `canonical_id`s on purpose --
an invented id would let a narrowing of the grammar, or of the manifest, pass unnoticed. The price
is that an identity change in the manifest (`port/authored/EpbSwitchPos` became
`port/authored/Epb/EpbSwitchPos` when ids became owner-qualified) leaves a *stale literal* behind
in whichever file nobody re-read. Most such literals are caught only indirectly, when a map is
cross-checked against the manifest; a constant that is only ever compared with itself is caught
by nothing. This module makes the next id change a red test rather than a stale literal.

The rule: an id quoted under the `extracted` or `authored` source tag whose collection token and
short name the committed manifest knows must be spelled exactly as the manifest spells it. Ids
whose short name the manifest does not know at all (`port-1`, `NoSuchPortAnywhere`, `Shared`,
the seeded bundles' `Ctrl/SwitchIn`, which bind a different reference) are synthetic by
construction and are not judged; the ones that *do* reuse a real short name deliberately --
a mis-owned spelling a join test needs, say -- are excluded by the explicit allow-list below,
which is itself checked for staleness.
"""

from __future__ import annotations

import re
from pathlib import Path

from tools.assessment.tests._epb_selection import ASSESSMENT_DIR, MANIFEST_PATH, load_yaml

TESTS_DIR = ASSESSMENT_DIR / "tests"
IDENTITY_MAP_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "identity-map"

#: An `arxml-graph-entity` id under a real source tag, as the manifest grammar spells one:
#: `<collection token>/<source tag>/<short-name path>`, the path `/`-joined identifiers.
QUOTED_ID = re.compile(
    r"architecture:arxml-graph-entity:"
    r"(?P<token>[a-z][a-z-]*)/(?P<tag>extracted|authored)/(?P<path>[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*)"
)

#: Synthetic ids that reuse a short name the EPB manifest knows, each with the reason it is
#: spelled that way on purpose. Every member must still be quoted somewhere the sweep reads --
#: an entry nothing quotes is a stale allow-list, and fails below.
ALLOWED_SYNTHETIC_IDS = {
    # `test_compare_expected_join.py`: the id a regeneration would mint if the owner were read from
    # the reader's `owner_key` (the internal behavior) rather than the owning component -- it must
    # *not* join, which is the point of the test that spells it.
    "architecture:arxml-graph-entity:port/authored/EpbCtrl/Behavior/EpbSwitchPos",
    # `test_compare_expected_join.py`: an owning-component segment on a collection no component owns,
    # which the join refuses as `malformed-canonical-id` -- the point of the test that spells it.
    "architecture:arxml-graph-entity:component/authored/X/Epb",
    # `test_compare_identity.py` / `test_identity_map_schema.py`: a grammatically well-formed id
    # the manifest deliberately does not carry; listed so that the exclusion is visible here, not
    # merely an accident of its short name being unknown.
    "architecture:arxml-graph-entity:port/authored/NoSuchPortAnywhere",
    # `test_compare_oracle.py`: the id the `unmapped-canonical-id` finding is provoked with.
    "architecture:arxml-graph-entity:port/authored/NotAFact",
    # The seeded comparison bundle (`fixtures/identity-map/seeded/`, `_oracle_inputs.py`)
    # binds a different reference; its ids are real *there*, not in the EPB manifest.
    "architecture:arxml-graph-entity:component/authored/Ctrl",
    "architecture:arxml-graph-entity:compu-method/authored/SwitchScale",
    "architecture:arxml-graph-entity:data-type/authored/SwitchType",
    "architecture:arxml-graph-entity:interface/authored/ActrIf",
    "architecture:arxml-graph-entity:interface/authored/SwitchIf",
    "architecture:arxml-graph-entity:port/authored/Ctrl/ActrOut",
    "architecture:arxml-graph-entity:port/authored/Ctrl/SwitchIn",
}


def _swept_files() -> list[Path]:
    """Every test module but this one, and every identity-map fixture. This module is excluded
    because it spells every `ALLOWED_SYNTHETIC_IDS` member itself, and counting those would make
    the staleness check below unable to fail."""
    this_module = Path(__file__).resolve()
    return sorted(
        path for path in TESTS_DIR.glob("*.py") if path.resolve() != this_module
    ) + sorted(IDENTITY_MAP_FIXTURE_DIR.rglob("*.yaml"))


def _quoted_ids() -> dict[str, set[str]]:
    """Every matching id -> the files that spell it, over the swept files."""
    found: dict[str, set[str]] = {}
    for path in _swept_files():
        for match in QUOTED_ID.finditer(path.read_text(encoding="utf-8")):
            found.setdefault(match.group(0), set()).add(path.relative_to(ASSESSMENT_DIR).as_posix())
    return found


def _manifest_ids() -> set[str]:
    return {fact["canonical_id"] for fact in load_yaml(MANIFEST_PATH)["facts"]}


def _known_short_names(manifest_ids: set[str]) -> set[tuple[str, str]]:
    """`(collection token, short name)` pairs the manifest carries under a real source tag."""
    known = set()
    for canonical_id in manifest_ids:
        match = QUOTED_ID.fullmatch(canonical_id)
        if match is not None:
            known.add((match.group("token"), match.group("path").rsplit("/", 1)[-1]))
    return known


def test_every_quoted_real_id_is_spelled_as_the_committed_manifest_spells_it():
    manifest_ids = _manifest_ids()
    known = _known_short_names(manifest_ids)
    stale = {}
    for canonical_id, files in _quoted_ids().items():
        if canonical_id in manifest_ids or canonical_id in ALLOWED_SYNTHETIC_IDS:
            continue
        match = QUOTED_ID.fullmatch(canonical_id)
        short_name = match.group("path").rsplit("/", 1)[-1]
        if (match.group("token"), short_name) in known:
            stale[canonical_id] = sorted(files)
    assert stale == {}, (
        "ids that reuse a short name the EPB manifest knows but are not spelled as the manifest "
        f"spells them -- a stale literal, or a missing allow-list entry: {stale}"
    )


def test_the_sweep_sees_the_real_ids_the_suites_share():
    """Non-vacuity: the shared doubles' real port id is quoted and found, so an empty sweep --
    a moved directory, a regex that matches nothing -- cannot pass by finding nothing."""
    from tools.assessment.tests import _compare_doubles

    quoted = _quoted_ids()
    assert _compare_doubles.PORT in quoted
    assert "tests/_compare_doubles.py" in quoted[_compare_doubles.PORT]
    assert QUOTED_ID.fullmatch(_compare_doubles.PORT) is not None


def test_no_allow_list_entry_is_stale():
    """An allow-list member nothing quotes any more is a rule that protects nothing."""
    quoted = _quoted_ids()
    unquoted = sorted(ALLOWED_SYNTHETIC_IDS - set(quoted))
    assert unquoted == [], f"allow-listed but quoted nowhere the sweep reads: {unquoted}"


def test_the_staleness_check_does_not_count_this_module_as_a_quoting_site():
    """Non-vacuity of the test above: this module spells every allow-list member, so if the sweep
    read it, no entry could ever be stale. No allow-list member may be found *here*."""
    this_module = Path(__file__).resolve()
    assert this_module not in {path.resolve() for path in _swept_files()}
    here = this_module.relative_to(ASSESSMENT_DIR).as_posix()
    quoted = _quoted_ids()
    for canonical_id in ALLOWED_SYNTHETIC_IDS:
        assert here not in quoted.get(canonical_id, set()), canonical_id


def test_no_allow_list_entry_is_a_real_manifest_id():
    """The other direction: an allow-list member the manifest carries is not synthetic, and
    listing it would hide the next rename of that very id."""
    real = sorted(ALLOWED_SYNTHETIC_IDS & _manifest_ids())
    assert real == [], f"allow-listed but carried by the EPB manifest: {real}"
