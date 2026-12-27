"""`tools/assessment/workbench/storage.py` unit tests, plus the shared test scaffolding
`_workbench_fixtures.py` provides.

`storage.py` is the workbench's *only* door to workspace bytes, and the three properties this suite
pins down are what every later task's crash-consistency and tamper-detection story rests on:

1. **Content addressing is a real integrity check, not just a naming scheme.** A write derives the
   filename from the canonical-JSON digest of the content; every read recomputes that digest and
   compares it against the hash embedded in the filename it was asked to open. Corrupting a tracked
   object's bytes without also renaming the file -- exactly what an out-of-band edit or a torn write
   looks like -- is therefore detected on the next read rather than silently consumed. (The
   complementary check, a *self-consistent* file that is nevertheless the wrong content for the
   workspace, is Task 13's projection re-derivation: the two checks are independent, and each
   catches what the other cannot.)
2. **Rewriting identical content is a no-op -- and "identical" is checked, not assumed.** An object
   corrupted in place is rewritten rather than adopted, so a rebuild heals it instead of reporting
   a hash for bytes that no longer have it. The same content always addresses the same path, so
   an unchanged artifact is never rewritten -- asserted here through the file's mtime, not merely
   through the returned path being equal.
3. **The manifest replace is atomic (`os.replace` over a same-directory temp file).** A failure
   anywhere before it leaves the *old* `workspace.yaml` fully intact, which is what makes the commit
   protocol's "manifest replace is the commit point" claim true. Any content-addressed object
   written before such a failure is orphaned but harmless: it is referenced by no `objects` entry
   and read by nothing.

`_workbench_fixtures.make_bare_workspace` exists because Tasks 3-5's tests all need a valid
workspace *before* `init_workspace` (Task 7) exists to build one; its own tests here are what stop
that hand-built shape from drifting away from the schema it is standing in for.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

from tools.assessment import schema
from tools.assessment._canonical_json import canonical_json_bytes, canonical_json_digest
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.workbench import frozen_bundle, storage
from tools.assessment.workbench.errors import MAX_NESTING_DEPTH, WorkbenchError
from tools.assessment.workbench.workspace import WORKSPACE_MANIFEST_NAME

SAMPLE = {"profile_id": "epb-g0", "layers": ["architecture", "implementation"], "depth": 2}


def _hex_of(content) -> str:
    return canonical_json_digest(content).split(":", 1)[1]


# --------------------------------------------------------------------------
# the two spellings of one digest
# --------------------------------------------------------------------------


def test_content_digest_and_content_hash_hex_are_the_same_value_prefixed_and_bare():
    # Two spellings exist because both are needed -- the prefixed form is what a service *reports*,
    # the bare hex is what a *filename* carries -- and one function per spelling is what stops each
    # caller from re-attaching `sha256:` by hand.
    assert storage.content_digest(SAMPLE) == canonical_json_digest(SAMPLE)
    assert storage.content_digest(SAMPLE) == storage.DIGEST_PREFIX + storage.content_hash_hex(
        SAMPLE
    )


def test_content_digest_refuses_content_that_is_not_a_plain_json_tree(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        storage.content_digest({"path": tmp_path})

    assert excinfo.value.issue.code == "object-not-serializable"


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_content_digest_refuses_non_finite_numbers(number):
    # `canonical_json_digest` alone is too weak a gate: `json.dumps` runs with `allow_nan=True` by
    # default, so these serialize (to the bare tokens `NaN`/`Infinity`, which are not JSON) and
    # would be given a content address for bytes no strict reader can parse.
    assert canonical_json_bytes({"n": number})  # serializes today, and is still not JSON

    with pytest.raises(WorkbenchError) as excinfo:
        storage.content_digest({"n": number})

    assert excinfo.value.issue.code == "object-not-serializable"


def test_content_digest_refuses_non_string_object_keys():
    # `json.dumps` does not fail on these -- it silently stringifies them, so the digest would
    # address content that differs from what the caller handed over.
    with pytest.raises(WorkbenchError) as excinfo:
        storage.content_digest({1: "first", 2: "second"})

    assert excinfo.value.issue.code == "object-not-serializable"


def test_read_refuses_a_hand_written_object_carrying_nan(tmp_path):
    # `json.loads` accepts the bare `NaN`/`Infinity` tokens, so a hand-written object file can
    # carry them, hash consistently with its own filename, and flow out of here into a
    # `Result.data` that M2Db's stdio protocol could not transport. The filename is computed from
    # the same bytes, so this is *not* caught by the hash check -- only by the JSON-tree check.
    directory = tmp_path / "intake"
    directory.mkdir()
    body = b'{"n":NaN}'
    parsed = json.loads(body)
    assert parsed["n"] != parsed["n"]  # NaN != NaN: `json.loads` really did accept the token
    # Already canonical, so the file is genuinely self-consistent: hashing its bytes is the same
    # value `content_hash_hex` would recompute from the parsed object.
    assert canonical_json_bytes(json.loads(body)) == body
    digest = hashlib.sha256(body).hexdigest()
    path = directory / f"sut_profile-{digest}.json"
    path.write_bytes(body)

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(path)

    assert excinfo.value.code == "object-unreadable"


def test_content_digest_refuses_content_nested_past_the_recursion_limit():
    # Python 3.11's `json.dumps` raises `RecursionError` -- not a `ValueError` -- for such a tree, so
    # this used to escape untranslated from *both* directions: the write path, and (three lines
    # after its own guarded parse) `read_content_addressed_object`'s digest recomputation. The tree
    # is built iteratively, so the test itself never needs the stack it is probing.
    nested: list = []
    innermost = nested
    for _ in range(sys.getrecursionlimit() * 3):
        deeper: list = []
        innermost.append(deeper)
        innermost = deeper

    with pytest.raises(WorkbenchError) as excinfo:
        storage.content_digest(nested)

    assert excinfo.value.issue.code == "object-not-serializable"


def test_content_digest_admits_the_nesting_limit_and_not_a_level_more():
    tree: list = []
    for _ in range(MAX_NESTING_DEPTH - 1):
        tree = [tree]

    assert storage.content_digest(tree)
    with pytest.raises(WorkbenchError) as caught:
        storage.content_digest([tree])
    assert caught.value.code == "object-not-serializable"


def test_frozen_bundles_restated_digest_prefix_agrees_with_this_modules():
    # `frozen_bundle.py` stands below this module and has no module-level import of it, so it restates
    # the prefix. Restated, not forked: the two must never drift.
    assert frozen_bundle._DIGEST_PREFIX == storage.DIGEST_PREFIX


# --------------------------------------------------------------------------
# write_content_addressed_object
# --------------------------------------------------------------------------


def test_write_places_the_object_at_its_own_digest_suffixed_path(tmp_path):
    path = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)

    assert path.parent == tmp_path / "intake"
    assert path.name == f"sut_profile-{_hex_of(SAMPLE)}.json"
    assert path.read_bytes() == canonical_json_bytes(SAMPLE)


@pytest.mark.parametrize("category_dir", ["ws/intake", "./ws/intake", "../ws/intake"])
def test_write_returns_an_absolute_path_even_for_a_relative_category_directory(
    tmp_path, monkeypatch, category_dir
):
    # The returned path's one consumer is `commit`'s `updated_objects`, which rebases it onto the
    # workspace root. A path relative to the *process's* directory would be indistinguishable there
    # from an already-root-relative one, get stored verbatim, and then be joined against the root a
    # second time on every later read -- which is exactly how `-w ./my-assessment` used to corrupt a
    # manifest while reporting success.
    working = tmp_path / "cwd"
    working.mkdir()
    monkeypatch.chdir(working)

    path = storage.write_content_addressed_object(category_dir, "sut_profile", SAMPLE)

    assert path.is_absolute()
    assert path.is_file()
    assert path.parent.resolve() == (working / category_dir).resolve()


def test_write_does_not_consult_the_process_directory_for_an_absolute_category_directory(
    tmp_path, monkeypatch
):
    # `Path.cwd()` raises a bare `FileNotFoundError` once the process's working directory has been
    # deleted or renamed out from under it -- and a bare `OSError` leaving this module breaks the
    # "`WorkbenchError` and nothing else" contract every service above it relies on, surfacing as
    # exit 3. An absolute `category_dir` needs no anchoring, so the question is never asked.
    working = tmp_path / "cwd"
    working.mkdir()
    monkeypatch.chdir(working)
    working.rmdir()

    path = storage.write_content_addressed_object(tmp_path / "ws" / "intake", "sut_profile", SAMPLE)

    assert path.is_file()
    assert path.parent == tmp_path / "ws" / "intake"


def test_write_creates_the_category_directory_when_absent(tmp_path):
    path = storage.write_content_addressed_object(tmp_path / "deep" / "intake", "obj", SAMPLE)
    assert path.is_file()


def test_write_accepts_an_explicit_extension(tmp_path):
    path = storage.write_content_addressed_object(
        tmp_path / "reference", "reference_input_payload", SAMPLE, ext="yaml"
    )
    assert path.name.endswith(".yaml")
    # Canonical JSON is a YAML subset, so a `.yaml`-suffixed object still parses as YAML for any
    # consumer that expects it to -- while `read_content_addressed_object` parses it as JSON.
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == SAMPLE


def test_rewriting_identical_content_is_a_no_op(tmp_path):
    first = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    # A distinct, definitely-in-the-past mtime, so "unchanged" cannot be a coincidence of clock
    # granularity.
    os.utime(first, (1_000_000, 1_000_000))
    before = first.stat().st_mtime_ns

    again = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)

    assert again == first
    assert again.stat().st_mtime_ns == before


def test_writing_over_an_object_corrupted_in_place_heals_it_rather_than_adopting_it(tmp_path):
    # The write path's half of the integrity property. Short-circuiting on the path's *existence*
    # would let a rebuild return a `content_hash` for bytes that do not have it -- the caller is
    # told the object was written, an audit entry records it, and only a much later verifying read
    # discovers the corruption. The caller is holding the authoritative content, so healing it is
    # the only honest outcome.
    path = storage.write_content_addressed_object(tmp_path / "generated", "assessment_plan", SAMPLE)
    path.write_bytes(b'{"tampered": true}')

    again = storage.write_content_addressed_object(
        tmp_path / "generated", "assessment_plan", SAMPLE
    )

    assert again == path
    assert storage.read_content_addressed_object(again) == SAMPLE


def test_writing_over_a_truncated_object_heals_it(tmp_path):
    # The same hole from the other direction: a torn write leaves bytes that parse to nothing at a
    # path whose name promises a complete document.
    path = storage.write_content_addressed_object(tmp_path / "generated", "assessment_plan", SAMPLE)
    path.write_bytes(b"")

    again = storage.write_content_addressed_object(
        tmp_path / "generated", "assessment_plan", SAMPLE
    )

    assert storage.read_content_addressed_object(again) == SAMPLE


def test_different_content_gets_a_different_path_and_leaves_the_old_file_untouched(tmp_path):
    first = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    changed = dict(SAMPLE, depth=3)

    second = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", changed)

    assert second != first
    assert first.is_file() and second.is_file()
    assert storage.read_content_addressed_object(first) == SAMPLE
    assert storage.read_content_addressed_object(second) == changed


def test_write_is_key_order_independent(tmp_path):
    forwards = storage.write_content_addressed_object(tmp_path / "intake", "obj", {"a": 1, "b": 2})
    backwards = storage.write_content_addressed_object(tmp_path / "intake", "obj", {"b": 2, "a": 1})
    assert forwards == backwards


def test_write_leaves_no_temporary_files_behind(tmp_path):
    storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    assert [p.name for p in (tmp_path / "intake").iterdir()] == [
        f"sut_profile-{_hex_of(SAMPLE)}.json"
    ]


@pytest.mark.parametrize("base_name", ["", "../escape", "intake/obj", "obj.json", "obj name"])
def test_write_rejects_a_base_name_that_is_not_a_bare_slug(tmp_path, base_name):
    with pytest.raises(WorkbenchError) as excinfo:
        storage.write_content_addressed_object(tmp_path / "intake", base_name, SAMPLE)
    assert excinfo.value.code == "invalid-object-name"


@pytest.mark.parametrize("ext", ["", "js on", "../json", "json/../.."])
def test_write_rejects_a_malformed_extension(tmp_path, ext):
    with pytest.raises(WorkbenchError) as excinfo:
        storage.write_content_addressed_object(tmp_path / "intake", "obj", SAMPLE, ext=ext)
    assert excinfo.value.code == "invalid-object-name"


def test_write_rejects_content_that_is_not_a_json_tree(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        storage.write_content_addressed_object(tmp_path / "intake", "obj", {"path": tmp_path})
    assert excinfo.value.code == "object-not-serializable"


# --------------------------------------------------------------------------
# read_content_addressed_object
# --------------------------------------------------------------------------


def test_a_legitimately_written_object_round_trips_clean(tmp_path):
    path = storage.write_content_addressed_object(tmp_path / "generated", "assessment_plan", SAMPLE)
    assert storage.read_content_addressed_object(path) == SAMPLE


def test_read_rejects_a_hand_corrupted_object(tmp_path):
    path = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    # Bytes changed, filename (and therefore the embedded hash) deliberately left alone: the exact
    # shape of an out-of-band edit or a torn write.
    tampered = dict(SAMPLE, profile_id="epb-tampered")
    path.write_bytes(canonical_json_bytes(tampered))

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(path)
    assert excinfo.value.code == "content-hash-mismatch"
    assert excinfo.value.location == path.name


def test_read_rejects_an_object_whose_bytes_are_not_json(tmp_path):
    path = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    path.write_bytes(b"{ this is not json")

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(path)
    assert excinfo.value.code == "object-unreadable"


def test_read_rejects_an_object_nested_past_the_recursion_limit(tmp_path):
    # Python 3.11's `json.loads` raises `RecursionError` -- a `RuntimeError`, not a `ValueError` --
    # for such an input, so this used to be the one exception that left this module untranslated,
    # crossing every service boundary (each of which catches only `WorkbenchError`) and surfacing as
    # exit 3, "a genuine programming bug", for untrusted workspace content.
    path = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    depth = sys.getrecursionlimit() * 3
    path.write_text("[" * depth + "]" * depth, encoding="utf-8")

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(path)
    assert excinfo.value.code == "object-unreadable"
    assert excinfo.value.location == path.name


def test_read_reports_an_object_it_can_parse_but_not_re_serialize_as_unreadable(
    tmp_path, monkeypatch
):
    # A caller deep in the stack can leave the encoder too little of it for a document that was just
    # parsed, which then fails while the digest is recomputed. That must stay inside this function's
    # documented vocabulary -- an unusable file, not the write path's `object-not-serializable`,
    # which refuses content before it is written and which no read can honestly report.
    path = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)

    def _too_deep_to_serialize(_content):
        raise WorkbenchError(code="object-not-serializable", message="maximum recursion depth")

    monkeypatch.setattr(storage, "content_hash_hex", _too_deep_to_serialize)

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(path)
    assert excinfo.value.code == "object-unreadable"
    assert excinfo.value.location == path.name


def test_read_never_lets_a_recursion_error_escape_at_any_depth_around_the_limit(tmp_path):
    # Every depth in the sweep must come back as a `WorkbenchError` -- the module's contract is that
    # nothing else ever leaves it -- and the answer must change at the nesting limit and nowhere
    # else, whatever the interpreter's own limit is.
    directory = tmp_path / "intake"
    directory.mkdir()
    path = directory / f"sut_profile-{'a' * 64}.json"

    for depth in range(MAX_NESTING_DEPTH - 20, MAX_NESTING_DEPTH + 20):
        path.write_text("[" * depth + "]" * depth, encoding="utf-8")
        with pytest.raises(WorkbenchError) as excinfo:
            storage.read_content_addressed_object(path)
        # `content-hash-mismatch` for a depth that is parsed and hashed: the filename's hash is a
        # placeholder.
        admitted = depth <= MAX_NESTING_DEPTH
        expected = "content-hash-mismatch" if admitted else "object-unreadable"
        assert excinfo.value.code == expected, depth


def test_read_rejects_a_missing_object(tmp_path):
    absent = tmp_path / "intake" / f"sut_profile-{_hex_of(SAMPLE)}.json"
    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(absent)
    assert excinfo.value.code == "object-unreadable"


@pytest.mark.parametrize(
    "name",
    [
        "sut_profile.json",
        "sut_profile-deadbeef.json",
        "sut_profile-" + "z" * 64 + ".json",
        "sut_profile-" + "a" * 63 + ".json",
    ],
)
def test_read_rejects_a_path_carrying_no_full_content_hash(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(canonical_json_bytes(SAMPLE))

    with pytest.raises(WorkbenchError) as excinfo:
        storage.read_content_addressed_object(path)
    assert excinfo.value.code == "content-address-invalid"


def test_read_is_insensitive_to_whitespace_only_reserialization(tmp_path):
    # The digest is over the *parsed* object, not the raw bytes, so a re-indented but semantically
    # identical file still reads clean -- the check targets content drift, not formatting.
    path = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)
    path.write_text(json.dumps(SAMPLE, indent=2), encoding="utf-8")
    assert storage.read_content_addressed_object(path) == SAMPLE


# --------------------------------------------------------------------------
# atomic_replace_manifest
# --------------------------------------------------------------------------


def _manifest(status: str = "new") -> dict:
    return {
        "workspace_version": 1,
        "status": status,
        "objects": {},
        "last_operation": {
            "operation_id": "op-0001",
            "operation_type": "workspace-init",
            "actor": "assessor-1",
            "occurred_at": "2026-07-28T09:00:00Z",
            "detail": {},
        },
    }


def test_atomic_replace_writes_a_parseable_manifest(tmp_path):
    storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, _manifest())

    written = yaml.safe_load((tmp_path / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))
    assert written == _manifest()
    result = schema.validate_data(
        written, "assessment-workspace", source_label="<replaced manifest>"
    )
    assert result.ok, result.format_report()


def test_atomic_replace_uses_os_replace_from_a_same_directory_temp_file(tmp_path, monkeypatch):
    calls = []
    real_replace = os.replace

    def _spy(src, dst, *args, **kwargs):
        calls.append((Path(src), Path(dst)))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", _spy)
    storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, _manifest())

    assert len(calls) == 1
    source, destination = calls[0]
    assert destination == tmp_path / WORKSPACE_MANIFEST_NAME
    # Same directory, or `os.replace` would not be atomic (it can cross no filesystem boundary).
    assert source.parent == destination.parent


def test_atomic_replace_overwrites_an_existing_manifest_and_leaves_no_temp_files(tmp_path):
    storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, _manifest())
    storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, _manifest(status="reviewed"))

    written = yaml.safe_load((tmp_path / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))
    assert written["status"] == "reviewed"
    assert [p.name for p in tmp_path.iterdir()] == [WORKSPACE_MANIFEST_NAME]


def test_atomic_replace_refuses_a_manifest_that_does_not_survive_its_own_yaml_round_trip(tmp_path):
    # `yaml.safe_dump` writes U+0085 (NEL) into a quoted scalar raw and `yaml.safe_load` folds it
    # back to a space, so the manifest would read back carrying an actor nobody wrote -- while the
    # audit entry for the very same operation kept the original. That divergence is invisible: both
    # files are individually valid, and the commit precondition that compares them then compares two
    # values that no longer match. Refused at the emitter, before the target is touched.
    manifest = _manifest()
    manifest["last_operation"]["actor"] = "Alice\u0085Smith"
    (tmp_path / WORKSPACE_MANIFEST_NAME).write_bytes(b"previous: manifest\n")

    with pytest.raises(WorkbenchError) as excinfo:
        storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, manifest)

    assert excinfo.value.issue.code == "workspace-manifest-invalid"
    assert "round trip" in excinfo.value.issue.message
    # The commit point is a replace: a refused replace leaves the old manifest byte-for-byte.
    assert (tmp_path / WORKSPACE_MANIFEST_NAME).read_bytes() == b"previous: manifest\n"
    assert [p.name for p in tmp_path.iterdir()] == [WORKSPACE_MANIFEST_NAME]


@pytest.mark.parametrize(
    "actor",
    [
        "Zo\u00eb Ashbury-Guerin",
        "\U0001f600 robot",
        "with\ttab",
        "with\rcr",
        "with\u2028ls",
        "with\u2029ps",
    ],
    ids=["accented", "astral", "tab", "cr", "u2028", "u2029"],
)
def test_atomic_replace_accepts_every_value_yaml_does_round_trip(actor, tmp_path):
    # The round-trip check is a check, not a character blacklist: everything YAML can actually carry
    # still commits, including the two line separators the emitter quotes correctly.
    manifest = _manifest()
    manifest["last_operation"]["actor"] = actor

    storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, manifest)

    written = yaml.safe_load((tmp_path / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))
    assert written["last_operation"]["actor"] == actor


def test_atomic_replace_rejects_a_non_mapping_manifest(tmp_path):
    with pytest.raises(WorkbenchError) as excinfo:
        storage.atomic_replace_manifest(tmp_path, WORKSPACE_MANIFEST_NAME, ["not", "a", "manifest"])
    assert excinfo.value.code == "workspace-manifest-invalid"


def test_a_failure_between_content_write_and_manifest_replace_leaves_the_old_manifest_intact(
    tmp_path, monkeypatch
):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    manifest_path = root / WORKSPACE_MANIFEST_NAME
    before = manifest_path.read_bytes()

    # The new object lands first (this is the real write ordering), then the replace fails.
    written = storage.write_content_addressed_object(root / "intake", "sut_profile", SAMPLE)

    def _boom(*args, **kwargs):
        raise OSError("simulated crash before the commit point")

    monkeypatch.setattr(os, "replace", _boom)
    # Reported as a `WorkbenchError`, not the raw `OSError`: every service catches only
    # `WorkbenchError`, so an unwrapped one here would escape the public boundary as an exception.
    with pytest.raises(WorkbenchError) as caught:
        storage.atomic_replace_manifest(
            root, WORKSPACE_MANIFEST_NAME, _manifest(status="intake-complete")
        )
    assert caught.value.code == storage.WORKSPACE_MANIFEST_UNWRITABLE_CODE

    assert manifest_path.read_bytes() == before
    # The orphaned object is harmless by construction: no `objects` entry references it.
    assert written.is_file()
    assert "sut_profile" not in yaml.safe_load(before.decode("utf-8"))["objects"]
    # ...and the failed replace left no temp file lying around next to the manifest.
    assert sorted(p.name for p in root.iterdir() if p.is_file()) == [WORKSPACE_MANIFEST_NAME]


# --------------------------------------------------------------------------
# ordinary filesystem failures on the write path
# --------------------------------------------------------------------------
#
# `WorkbenchError` is this module's *whole* raised vocabulary, on the write path as much as the read
# path. Every public service catches `WorkbenchError` and nothing else, so a bare `OSError` from
# here would leave the service boundary as an exception -- exit 3, "a genuine programming bug", for
# what is really a read-only workspace or a full disk -- and M2Db's stdio protocol would have no
# `Result` to send. `audit`, `lock` and `cli/intake_commands` already wrap theirs the same way.


@contextlib.contextmanager
def _read_only(directory: Path):
    """Make `directory` un-writable for the body, restoring its mode afterwards."""
    original = directory.stat().st_mode
    directory.chmod(0o500)
    try:
        yield
    finally:
        directory.chmod(original)


def test_writing_an_object_into_an_unwritable_directory_raises_a_workbench_error(tmp_path):
    category = tmp_path / "intake"
    category.mkdir()

    with _read_only(category):
        with pytest.raises(WorkbenchError) as caught:
            storage.write_content_addressed_object(category, "sut_profile", SAMPLE)

    assert caught.value.code == storage.OBJECT_UNWRITABLE_CODE
    assert caught.value.location.startswith("sut_profile-")
    assert isinstance(caught.value.__cause__, OSError)


def test_writing_an_object_whose_category_directory_cannot_be_created_raises_a_workbench_error(
    tmp_path,
):
    # The `mkdir` half of the same write, which runs before the temp file is ever opened.
    parent = tmp_path / "workspace"
    parent.mkdir()

    with _read_only(parent):
        with pytest.raises(WorkbenchError) as caught:
            storage.write_content_addressed_object(parent / "generated", "assessment_plan", SAMPLE)

    assert caught.value.code == storage.OBJECT_UNWRITABLE_CODE


def test_replacing_the_manifest_in_an_unwritable_root_raises_a_workbench_error(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    before = (root / WORKSPACE_MANIFEST_NAME).read_bytes()

    with _read_only(root):
        with pytest.raises(WorkbenchError) as caught:
            storage.atomic_replace_manifest(
                root, WORKSPACE_MANIFEST_NAME, _manifest(status="reviewed")
            )

    assert caught.value.code == storage.WORKSPACE_MANIFEST_UNWRITABLE_CODE
    assert caught.value.location == WORKSPACE_MANIFEST_NAME
    # The old manifest is exactly as it was: nothing was replaced, nothing was truncated.
    assert (root / WORKSPACE_MANIFEST_NAME).read_bytes() == before


def test_a_non_oserror_failure_still_propagates_unchanged_and_leaves_no_temp_file(
    tmp_path, monkeypatch
):
    # Only *filesystem* conditions become issues. A test's injected crash (and `KeyboardInterrupt`)
    # must still travel unchanged, or the crash-injection seams of `test_plan_service*.py` would
    # start catching their own injections.
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")

    def _boom(*args, **kwargs):
        raise _workbench_fixtures.SimulatedCrash("not a filesystem condition")

    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(_workbench_fixtures.SimulatedCrash):
        storage.atomic_replace_manifest(root, WORKSPACE_MANIFEST_NAME, _manifest(status="reviewed"))

    assert sorted(p.name for p in root.iterdir() if p.is_file()) == [WORKSPACE_MANIFEST_NAME]


# --------------------------------------------------------------------------
# `_workbench_fixtures`: the shared, hand-built scaffolding
# --------------------------------------------------------------------------


def test_make_bare_workspace_creates_the_five_lifecycle_directories_but_not_frozen(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")

    for name in ("intake", "reference", "generated", "reviews", "audit"):
        assert (root / name).is_dir(), name
    assert not (root / "frozen").exists()


def test_make_bare_workspace_manifest_is_schema_valid_and_loadable(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    manifest = yaml.safe_load((root / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))

    result = schema.validate_data(manifest, "assessment-workspace", source_label="<bare workspace>")
    assert result.ok, result.format_report()
    assert manifest["last_operation"]["actor"] == "assessor-1"


def test_make_bare_workspace_writes_a_matching_audit_entry(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(tmp_path, actor="assessor-1")
    manifest = yaml.safe_load((root / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))
    operation = manifest["last_operation"]

    lines = (
        (root / _workbench_fixtures.AUDIT_LOG_RELATIVE_PATH)
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event == {
        "event_id": operation["operation_id"],
        "event_type": operation["operation_type"],
        "occurred_at": operation["occurred_at"],
        "actor": operation["actor"],
        "detail": operation["detail"],
    }


def test_make_bare_workspace_accepts_a_status_and_tracked_objects(tmp_path):
    root = _workbench_fixtures.make_bare_workspace(
        tmp_path,
        actor="assessor-1",
        status="plan-generated",
        objects={"assessment_plan": "generated/assessment_plan-" + "a" * 64 + ".json"},
    )
    manifest = yaml.safe_load((root / WORKSPACE_MANIFEST_NAME).read_text(encoding="utf-8"))
    assert manifest["status"] == "plan-generated"
    assert "assessment_plan" in manifest["objects"]


def test_make_bare_workspace_roots_are_distinct_per_call(tmp_path):
    first = _workbench_fixtures.make_bare_workspace(tmp_path, actor="a")
    second = _workbench_fixtures.make_bare_workspace(tmp_path, actor="b", name="other-workspace")
    assert first != second
    assert first.is_dir() and second.is_dir()


def test_inject_crash_after_manifest_replace_stops_the_audit_append(tmp_path, monkeypatch):
    # `audit.py` lands in Task 4; the helper resolves `append_audit_event` on the `audit` module at
    # call time, so its contract is exercised here against a stand-in module. Tasks 5, 7 and 8 use
    # it against the real one unchanged.
    stub = ModuleType("tools.assessment.workbench.audit")
    appended = []
    stub.append_audit_event = lambda *args, **kwargs: appended.append((args, kwargs))
    monkeypatch.setitem(sys.modules, "tools.assessment.workbench.audit", stub)

    crash = _workbench_fixtures.inject_crash_after_manifest_replace(monkeypatch)

    with pytest.raises(crash):
        stub.append_audit_event(tmp_path, {"event_id": "op-1"})
    assert appended == []


# --------------------------------------------------------------------------
# The raw-bytes sibling: file_content_hash / write_file_object / read_file_object
# (M3A-1 Task 3)
#
# The JSON primitives above address a *tree* by the digest of its canonical serialization. A
# developer's instruction set, a configuration baseline and (in M3A-2) a collected evidence file are
# not trees and must not be interpreted at all, so they get a sibling that hashes the bytes it was
# handed. Sibling, not generalization: one digest answers "what does this content mean", the other
# "what are these exact bytes", and a single function answering both would make a digest ambiguous.
# --------------------------------------------------------------------------

BINARY_SAMPLE = b"\x00\x01\x02\xff\xfe binary payload \x00"
TEXT_SAMPLE = "инструкция: открыть проект\n".encode()


def _source(tmp_path: Path, name: str = "instructions.md", payload: bytes = TEXT_SAMPLE) -> Path:
    source = tmp_path / "incoming"
    source.mkdir(exist_ok=True)
    path = source / name
    path.write_bytes(payload)
    return path


def test_file_content_hash_is_the_digest_of_the_bytes_themselves(tmp_path):
    path = _source(tmp_path, payload=BINARY_SAMPLE)

    assert storage.file_content_hash(path) == (
        storage.DIGEST_PREFIX + hashlib.sha256(BINARY_SAMPLE).hexdigest()
    )


def test_one_read_serves_both_the_digest_and_the_store(tmp_path):
    # The pair a caller that must hash *and* store the same file uses instead of two path-taking
    # calls: `session declare` records the digest in a declaration document and stores the bytes
    # beside it, and two reads of a file this project does not own could return different bytes --
    # a divergence nothing downstream could detect, because each digest verifies against its own
    # read.
    source = _source(tmp_path, payload=BINARY_SAMPLE)

    payload = storage.read_source_bytes(source)
    digest = storage.bytes_digest(payload)
    stored = storage.write_bytes_object(
        tmp_path / "declarations", "configuration_baseline", payload
    )

    assert payload == BINARY_SAMPLE
    assert digest == storage.file_content_hash(source)
    assert storage.read_file_object(stored) == BINARY_SAMPLE
    assert storage.file_content_hash(stored) == digest


def test_read_source_bytes_refuses_a_file_it_cannot_read(tmp_path):
    with pytest.raises(WorkbenchError) as caught:
        storage.read_source_bytes(tmp_path / "not-there.md")

    assert caught.value.issue.code == "object-unreadable"


def test_write_bytes_object_refuses_a_base_name_that_is_not_a_slug(tmp_path):
    # The same guard `write_file_object` applies, restated because this spelling is reachable on its
    # own: a base name can arrive from untrusted content, and one carrying `/` or `..` would place
    # the write outside its category directory.
    with pytest.raises(WorkbenchError) as caught:
        storage.write_bytes_object(tmp_path / "declarations", "../escape", b"payload")

    assert caught.value.issue.code == "invalid-object-name"


def test_file_content_hash_differs_from_the_json_digest_of_the_same_document(tmp_path):
    # The two digests answer different questions, and this is the case that proves they are not
    # interchangeable: the same document, formatted for a human, hashes one way as bytes and another
    # way as a tree.
    document = {"b": 1, "a": 2}
    pretty = json.dumps(document, indent=2).encode("utf-8")
    path = _source(tmp_path, name="baseline.json", payload=pretty)

    assert storage.file_content_hash(path) != storage.content_digest(document)


@pytest.mark.parametrize("payload", [BINARY_SAMPLE, TEXT_SAMPLE, b""])
def test_write_file_object_round_trips_its_bytes(tmp_path, payload):
    path = storage.write_file_object(
        tmp_path / "declarations", "developer_instructions", _source(tmp_path, payload=payload)
    )

    assert storage.read_file_object(path) == payload


@pytest.mark.parametrize("name", ["Makefile", "baseline.tar.gz", "README", "a.b.c.d"])
def test_write_file_object_accepts_any_source_filename(tmp_path, name):
    # The stored name is `<base_name>-<64 hex>.bin` whatever the source was called: a developer's
    # file is not required to have a slug-safe suffix, and its original name is recorded in the
    # declaration's `locator` rather than in the object's path.
    source = _source(tmp_path, name=name, payload=BINARY_SAMPLE)

    path = storage.write_file_object(tmp_path / "declarations", "configuration_baseline", source)

    assert path.name == f"configuration_baseline-{hashlib.sha256(BINARY_SAMPLE).hexdigest()}.bin"
    assert storage.read_file_object(path) == BINARY_SAMPLE


def test_write_file_object_returns_an_absolute_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = _source(tmp_path)

    path = storage.write_file_object(Path("declarations"), "developer_instructions", source)

    assert path.is_absolute()


def test_write_file_object_is_a_no_op_when_the_bytes_are_already_there(tmp_path, monkeypatch):
    # Asserted through the publish itself rather than through `st_mtime_ns`: a timestamp is a proxy
    # for "did not rewrite" that a coarse filesystem clock can make true of a rewrite, and the spy
    # the test three functions below already installs states the property directly.
    source = _source(tmp_path)
    first = storage.write_file_object(tmp_path / "declarations", "developer_instructions", source)
    calls = []
    real_replace = os.replace

    def _spy(src, dst, *args, **kwargs):
        calls.append((Path(src), Path(dst)))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", _spy)

    second = storage.write_file_object(tmp_path / "declarations", "developer_instructions", source)

    assert second == first
    assert calls == []


def test_write_file_object_heals_an_object_corrupted_in_place(tmp_path):
    source = _source(tmp_path)
    path = storage.write_file_object(tmp_path / "declarations", "developer_instructions", source)
    path.write_bytes(b"tampered")

    again = storage.write_file_object(tmp_path / "declarations", "developer_instructions", source)

    assert again == path
    assert storage.read_file_object(again) == TEXT_SAMPLE


def test_write_file_object_uses_os_replace_from_a_same_directory_temp_file(tmp_path, monkeypatch):
    calls = []
    real_replace = os.replace

    def _spy(src, dst, *args, **kwargs):
        calls.append((Path(src), Path(dst)))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", _spy)
    storage.write_file_object(
        tmp_path / "declarations", "developer_instructions", _source(tmp_path)
    )

    assert len(calls) == 1
    src, dst = calls[0]
    assert src.parent == dst.parent


def test_write_file_object_reports_an_unreadable_source(tmp_path):
    with pytest.raises(WorkbenchError) as caught:
        storage.write_file_object(
            tmp_path / "declarations", "developer_instructions", tmp_path / "nowhere.md"
        )

    assert caught.value.issue.code == "object-unreadable"


def test_write_file_object_reports_an_unwritable_destination(tmp_path):
    occupied = tmp_path / "declarations"
    occupied.write_text("not a directory", encoding="utf-8")

    with pytest.raises(WorkbenchError) as caught:
        storage.write_file_object(occupied, "developer_instructions", _source(tmp_path))

    assert caught.value.issue.code == storage.OBJECT_UNWRITABLE_CODE


@pytest.mark.parametrize("base_name", ["not a slug", "../escape"])
def test_write_file_object_refuses_a_base_name_that_is_not_a_slug(tmp_path, base_name):
    with pytest.raises(WorkbenchError) as caught:
        storage.write_file_object(tmp_path / "declarations", base_name, _source(tmp_path))

    assert caught.value.issue.code == "invalid-object-name"


def test_read_file_object_detects_an_out_of_band_edit(tmp_path):
    path = storage.write_file_object(
        tmp_path / "declarations", "developer_instructions", _source(tmp_path)
    )
    path.write_bytes(TEXT_SAMPLE + b"one more line\n")

    with pytest.raises(WorkbenchError) as caught:
        storage.read_file_object(path)

    assert caught.value.issue.code == "content-hash-mismatch"


def test_read_file_object_refuses_a_name_that_is_not_content_addressed(tmp_path):
    path = _source(tmp_path)

    with pytest.raises(WorkbenchError) as caught:
        storage.read_file_object(path)

    assert caught.value.issue.code == "content-address-invalid"


def test_read_file_object_reports_a_missing_file(tmp_path):
    with pytest.raises(WorkbenchError) as caught:
        storage.read_file_object(tmp_path / f"x-{'a' * 64}.bin")

    assert caught.value.issue.code == "object-unreadable"


def test_a_file_object_holding_json_is_refused_by_the_json_readers_hash_check(tmp_path):
    # The two stores must not be crossable. A human-formatted JSON document stored as *bytes* is
    # named for the digest of those bytes; the JSON reader re-hashes the canonical serialization of
    # what it parsed, which is a different value -- so the crossing is caught by the hash check
    # itself, not merely by the filename pattern (`.bin` parses as a content address perfectly well).
    pretty = json.dumps({"b": 1, "a": 2}, indent=2).encode("utf-8")
    path = storage.write_file_object(
        tmp_path / "declarations",
        "configuration_baseline",
        _source(tmp_path, name="baseline.json", payload=pretty),
    )

    with pytest.raises(WorkbenchError) as caught:
        storage.read_content_addressed_object(path)

    assert caught.value.issue.code == "content-hash-mismatch"


def test_a_json_object_read_through_the_bytes_reader_is_not_an_error(tmp_path):
    # The reverse crossing is *not* refused, and that is correct rather than a gap: a JSON object
    # file holds exactly `canonical_json_bytes(content)`, and its filename carries the digest of
    # those very bytes, so "what are these exact bytes" has a true answer here. What comes back is
    # the serialization, not the tree -- a caller that wanted the tree used the wrong reader, which
    # is a bug in the caller and not a corrupt object for this module to report.
    written = storage.write_content_addressed_object(tmp_path / "intake", "sut_profile", SAMPLE)

    assert storage.read_file_object(written) == canonical_json_bytes(SAMPLE)


# --------------------------------------------------------------------------
# A category directory that is a link
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "write",
    [
        lambda directory: storage.write_content_addressed_object(directory, "thing", {"a": 1}),
        lambda directory: storage.write_bytes_object(directory, "thing", b"a"),
    ],
    ids=["json", "bytes"],
)
def test_nothing_is_written_through_a_category_directory_that_leads_out(tmp_path, write):
    # The commit refuses such an object, and by then its bytes would already lie outside.
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "leaves").symlink_to("../outside")
    (root / "not-there").symlink_to("../new")
    (root / "within").mkdir()
    (root / "stays").symlink_to("within")

    for name in ("leaves", "not-there"):
        with pytest.raises(WorkbenchError) as caught:
            write(root / name)
        assert caught.value.code == "workspace-path-escape"
    assert list(outside.iterdir()) == []
    assert not (tmp_path / "new").exists()

    assert write(root / "stays").exists()
    assert len(list((root / "within").iterdir())) == 1
