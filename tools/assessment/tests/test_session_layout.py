"""`workbench/session_manifest.py`'s layout half.

The Python side of the contract `test_session_schema.py` describes: everything the session manifest's
schema deliberately does **not** express, plus the two things a layout owes the shared commit
protocol.

1. **What the schema cannot say.** No `schemas/*.json` document in this repo may declare an `enum`,
   and a workbench *lifecycle* status is not an assessment-vocabulary term either, so `status`'s
   closed membership is :data:`STATUS_VALUES` and is enforced here. The same split covers
   `session_version` -- the schema pins the type (and, as `test_session_schema.py` shows, accepts
   `1.0` as an integer), while :data:`SUPPORTED_SESSION_VERSIONS` pins the value this workbench can
   actually read.

2. **What the layout owes the protocol.** `path_for` is *inherited* from
   `layout.ManifestLayout` rather than reimplemented -- asserted here directly, because the whole
   reason M3A-1 generalized that guard was so a session could not end up defended less well than a
   workspace by omission. And `to_manifest` must round-trip a loaded manifest **with `session_id`
   and `plan_binding` intact**: that requirement is why `ManifestLayout.to_manifest` is abstract, and
   a shared four-key builder would silently drop a session's binding on every single commit.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from tools.assessment._canonical_json import canonical_json_bytes
from tools.assessment.tests.test_session_schema import (
    minimal_valid_session,
    plan_binding,
)
from tools.assessment.workbench import assessment_session, session_manifest
from tools.assessment.workbench.assessment_session import (
    SESSION_MANIFEST_NAME,
    SESSION_VERSION,
    STATUS_VALUES,
    SUPPORTED_SESSION_VERSIONS,
)
from tools.assessment.workbench.errors import WorkbenchError
from tools.assessment.workbench.layout import ManifestLayout
from tools.assessment.workbench.session_manifest import SessionLayout, _load_layout


def _write_manifest(root: Path, manifest: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / SESSION_MANIFEST_NAME
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return path


def _layout(root: Path, **overrides) -> SessionLayout:
    kwargs = dict(
        root=root,
        session_version=SESSION_VERSION,
        session_id="ses-0001",
        status="new",
        plan_binding=plan_binding(),
        objects={},
        last_operation=None,
    )
    kwargs.update(overrides)
    return SessionLayout(**kwargs)


# --------------------------------------------------------------------------
# What the layout owes the shared commit protocol
# --------------------------------------------------------------------------


def test_the_session_layout_is_a_manifest_layout():
    assert issubclass(SessionLayout, ManifestLayout)


def test_the_layout_names_its_own_manifest_schema_and_status_set():
    assert SessionLayout.manifest_name == "session.yaml"
    assert SessionLayout.schema_name == "assessment-session"
    assert SessionLayout.status_values == STATUS_VALUES


def test_the_status_set_is_exactly_the_four_reachable_states():
    # `closed` arrived with M3A-2b, exactly as the comment this test used to carry predicted: the
    # status was withheld while no checkpoint existed, because declaring it then would have been a
    # contract asserting a transition nothing could perform. `session close --confirm` performs it
    # now, and it is terminal -- there is no fifth state and no way back out of this one.
    assert STATUS_VALUES == frozenset({"new", "declaring", "open", "closed"})


def test_to_manifest_round_trips_a_loaded_manifest_byte_identically(tmp_path):
    manifest = minimal_valid_session()
    manifest["objects"] = {"participant_register": "participants/register-abc.json"}
    layout = SessionLayout.from_manifest(tmp_path, manifest)

    rebuilt = layout.to_manifest(manifest["status"], {}, manifest["last_operation"])

    assert canonical_json_bytes(rebuilt) == canonical_json_bytes(manifest)


def test_to_manifest_carries_the_session_id_and_plan_binding_through(tmp_path):
    # The reason `ManifestLayout.to_manifest` is abstract rather than shared: a four-key builder
    # shaped for a workspace would drop both of these on every commit, and the schema check that
    # sits directly above the commit point would then refuse the manifest.
    manifest = minimal_valid_session()
    layout = SessionLayout.from_manifest(tmp_path, manifest)

    rebuilt = layout.to_manifest("declaring", {}, manifest["last_operation"])

    assert rebuilt["session_id"] == manifest["session_id"]
    assert rebuilt["plan_binding"] == manifest["plan_binding"]
    assert rebuilt["status"] == "declaring"


def test_to_manifest_writes_back_the_loaded_version_not_the_module_constant(tmp_path):
    # `SUPPORTED_SESSION_VERSIONS` is kept separate from `SESSION_VERSION` precisely so a later
    # format bump can stay backward-compatible; a commit that silently upgraded the manifest it
    # rewrote would defeat that.
    manifest = minimal_valid_session()
    layout = _layout(tmp_path, session_version=7)

    rebuilt = layout.to_manifest("new", {}, manifest["last_operation"])

    assert rebuilt["session_version"] == 7


def test_to_manifest_merges_object_entries_over_the_loaded_ones(tmp_path):
    layout = _layout(tmp_path, objects={"kept": "participants/kept.json", "replaced": "old.json"})

    rebuilt = layout.to_manifest(
        "new", {"replaced": "new.json", "added": "declarations/a.bin"}, None
    )

    assert rebuilt["objects"] == {
        "kept": "participants/kept.json",
        "replaced": "new.json",
        "added": "declarations/a.bin",
    }


def test_to_manifest_does_not_mutate_the_layout(tmp_path):
    layout = _layout(tmp_path, objects={"kept": "participants/kept.json"})

    layout.to_manifest("open", {"added": "declarations/a.bin"}, None)

    assert dict(layout.objects) == {"kept": "participants/kept.json"}
    assert layout.status == "new"


def test_from_manifest_copies_the_mappings_out_of_the_parsed_manifest(tmp_path):
    manifest = minimal_valid_session()
    layout = SessionLayout.from_manifest(tmp_path, manifest)

    manifest["objects"]["injected"] = "elsewhere.json"
    manifest["plan_binding"]["freeze_id"] = "frz-tampered"

    assert "injected" not in layout.objects
    assert layout.plan_binding["freeze_id"] == "frz-0001"


# --------------------------------------------------------------------------
# `path_for` is inherited, not reimplemented
# --------------------------------------------------------------------------


def test_path_for_is_the_inherited_guard_rather_than_a_second_implementation():
    assert "path_for" not in vars(SessionLayout)
    assert SessionLayout.path_for is ManifestLayout.path_for


def test_path_for_resolves_a_tracked_object_inside_the_session_root(tmp_path):
    layout = _layout(tmp_path, objects={"participant_register": "participants/register.json"})

    resolved = layout.path_for("participant_register")

    assert resolved == Path(os.path.realpath(tmp_path / "participants" / "register.json"))


def test_path_for_refuses_an_unknown_object(tmp_path):
    with pytest.raises(WorkbenchError) as caught:
        _layout(tmp_path).path_for("participant_register")

    assert caught.value.issue.code == "unknown-object"
    assert SESSION_MANIFEST_NAME in caught.value.issue.message


@pytest.mark.parametrize(
    "relative", ["/etc/passwd", "../outside.json", "participants/../../outside.json"]
)
def test_path_for_refuses_a_lexical_escape(tmp_path, relative):
    layout = _layout(tmp_path, objects={"participant_register": relative})

    with pytest.raises(WorkbenchError) as caught:
        layout.path_for("participant_register")

    assert caught.value.issue.code == "workspace-path-escape"


def test_path_for_refuses_a_symlinked_component_that_leaves_the_root(tmp_path):
    # The one escape shape no lexical check can see, which is why the guard is shared rather than
    # restated per root: a session must not be defended less well than a workspace by omission.
    root = tmp_path / "session"
    (root / "participants").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "register.json").write_text("{}", encoding="utf-8")
    (root / "participants" / "linked").symlink_to(outside)

    layout = _layout(root, objects={"participant_register": "participants/linked/register.json"})

    with pytest.raises(WorkbenchError) as caught:
        layout.path_for("participant_register")

    assert caught.value.issue.code == "workspace-path-escape"


# --------------------------------------------------------------------------
# `_load_layout`'s three refusals
# --------------------------------------------------------------------------


def test_load_layout_reads_a_valid_manifest(tmp_path):
    _write_manifest(tmp_path, minimal_valid_session())

    layout = _load_layout(tmp_path)

    assert layout.session_id == "ses-0001"
    assert layout.status == "new"
    assert layout.plan_binding["freeze_id"] == "frz-0001"


def test_load_layout_reports_a_root_that_is_not_a_session(tmp_path):
    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "session-not-found"


def test_load_layout_refuses_a_manifest_that_is_not_schema_valid(tmp_path):
    manifest = minimal_valid_session()
    del manifest["plan_binding"]["content_hashes"]
    _write_manifest(tmp_path, manifest)

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "workspace-manifest-invalid"


def test_load_layout_refuses_unparseable_yaml(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / SESSION_MANIFEST_NAME).write_text("session_version: [\n", encoding="utf-8")

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "workspace-manifest-invalid"


def test_load_layout_refuses_an_unsupported_version(tmp_path):
    manifest = minimal_valid_session()
    manifest["session_version"] = max(SUPPORTED_SESSION_VERSIONS) + 1
    _write_manifest(tmp_path, manifest)

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "unsupported-workspace-version"


def test_load_layout_refuses_a_status_outside_the_closed_set(tmp_path):
    # Schema-valid (the schema declares no `enum`) and still refused here, which is the whole point
    # of the split.
    manifest = minimal_valid_session()
    manifest["status"] = "sealed"
    _write_manifest(tmp_path, manifest)

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "unknown-workspace-status"


def test_from_manifest_refuses_a_float_valued_version(tmp_path):
    # The other half of `test_session_schema.py`'s float case: the schema accepts `1.0` as an
    # integer, and this is where it stops.
    manifest = minimal_valid_session()
    manifest["session_version"] = 1.0

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"


def test_from_manifest_refuses_a_boolean_version(tmp_path):
    # `bool` is an `int` subclass; `True` is a malformed manifest, not version 1.
    manifest = minimal_valid_session()
    manifest["session_version"] = True

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"


@pytest.mark.parametrize(
    "field", ["session_version", "session_id", "status", "plan_binding", "objects"]
)
def test_from_manifest_refuses_a_missing_required_field(tmp_path, field):
    manifest = minimal_valid_session()
    del manifest[field]

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"


def test_from_manifest_accepts_an_absent_last_operation(tmp_path):
    # Modelled optional for the one caller whose in-memory layout precedes the first manifest
    # (`init_session`), exactly as `WorkspaceLayout` does. A manifest *on disk* without one is still
    # refused, by the schema, at `_load_layout`.
    manifest = minimal_valid_session()
    del manifest["last_operation"]

    layout = SessionLayout.from_manifest(tmp_path, manifest)

    assert layout.last_operation is None


#: Six YAML-only `last_operation.detail` payloads, the same set `test_workspace.py` pins for the
#: workspace root -- because the guard is the same guard, and a session may not be defended less
#: well than a workspace by omission. Each parses to something JSON cannot carry, and each survives
#: `assessment-session.schema.json` because `last_operation.detail` is deliberately open.
#:
#: The first three fail `json.dumps` outright, so `canonical_json_bytes` catches them. The last
#: three are the subtler half, and the reason "does it serialize?" is the wrong question:
#: `json.dumps` runs with `allow_nan=True` by default and writes the bare tokens `NaN`/`Infinity`
#: (not JSON -- a strict parser on the far side of M2Db's stdio protocol rejects them), and it
#: silently *stringifies* non-string object keys, so what a consumer reads back is not what the
#: manifest held. Both serialize "successfully" and are still not JSON; only `json_tree_defect`
#: refuses them.
_YAML_ONLY_DETAILS = {
    "binary-scalar": "  detail:\n    blob: !!binary AQ==\n",
    "date-scalar": "  detail:\n    captured_on: 2026-01-01\n",
    "cyclic-alias": "  detail: &loop\n    self: *loop\n",
    "not-a-number": "  detail:\n    n: .nan\n",
    "infinity": "  detail:\n    n: .inf\n",
    "numeric-keys": "  detail:\n    1: first\n    2: second\n",
}


def _write_manifest_with_detail(root: Path, name: str) -> None:
    _write_manifest(root, minimal_valid_session())
    path = root / SESSION_MANIFEST_NAME
    text = path.read_text(encoding="utf-8")
    assert text.endswith("  detail: {}\n")
    path.write_text(text[: -len("  detail: {}\n")] + _YAML_ONLY_DETAILS[name], encoding="utf-8")


@pytest.mark.parametrize("name", sorted(_YAML_ONLY_DETAILS))
def test_load_layout_refuses_a_manifest_that_is_not_a_plain_json_tree(tmp_path, name):
    # YAML is a superset of JSON, and schema-valid is not the same as JSON: a bare date parses to
    # `datetime.date`, `.nan` parses to a float no strict JSON reader can be handed, and an unquoted
    # integer key parses to a key JSON has no form for. None of them can cross M2Db's stdio
    # protocol, so none of them may load `ok`.
    _write_manifest_with_detail(tmp_path, name)

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("manifest", [[], "session.yaml", 7, None])
def test_from_manifest_refuses_a_manifest_that_is_not_a_mapping(tmp_path, manifest):
    # A manifest is untrusted bytes until this function has finished with it, so every
    # shape that is not a mapping is a `WorkbenchError` rather than the `TypeError` a `in` test or a
    # `["..."]` lookup would raise one line later.
    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("key", [1, 1.5, True, None, ""])
def test_from_manifest_refuses_an_objects_key_that_is_not_a_non_empty_string(tmp_path, key):
    # A manifest is YAML, and YAML keys need not be strings: `1: declarations/x.json` parses to an
    # integer key that the schema's *values-only* constraint accepted before `propertyNames` was
    # added, and that `isinstance(objects, Mapping)` accepts still. Every reader downstream treats
    # an object name as a string -- `session_declarations._is_declaration_document_name` calls
    # `name.endswith` on it -- so without this guard `session show` and `session open` raise
    # `AttributeError` and reach the CLI as exit 3 for a manifest an assessor edited.
    manifest = minimal_valid_session()
    manifest["objects"] = {key: "declarations/x.json"}

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"
    assert "objects" in caught.value.issue.message


def test_load_layout_refuses_a_manifest_whose_objects_keys_are_all_non_strings(tmp_path):
    # The reachable spelling of the same defect, and the one the canonical-JSON guard does *not*
    # catch: `json.dumps(sort_keys=True)` only raises when the key types are *mixed*, so a manifest
    # whose keys are uniformly integers passes every other check on the way in.
    manifest = minimal_valid_session()
    manifest["objects"] = {1: "declarations/x.json"}
    _write_manifest(tmp_path, manifest)

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("key", [1, 1.5, True, None, ""])
def test_from_manifest_refuses_a_content_hashes_key_that_is_not_a_non_empty_string(tmp_path, key):
    # `objects` is not the only free-keyed map a session manifest carries, and `content_hashes` is
    # read by name exactly the same way: `verify_plan_binding` unions these keys with the six
    # `frozen_bundle._FROZEN_ARTIFACT_NAMES` and `sorted()`s the union, which raises `TypeError`
    # ("'<' not supported between instances of 'str' and 'int'") on the mixed set that produces --
    # exit 3, "a genuine programming bug", for a manifest an assessor edited.
    manifest = minimal_valid_session()
    manifest["plan_binding"]["content_hashes"] = {key: "sha256:" + "a" * 64}

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"
    assert "plan_binding.content_hashes" in caught.value.issue.message


@pytest.mark.parametrize("recorded", [["assessment_plan"], "assessment_plan", 7])
def test_from_manifest_refuses_content_hashes_that_is_not_a_mapping(tmp_path, recorded):
    # The type check `objects` has, on the map beside it: `bound_artifact_path` calls `.get(name)`
    # on this value, so a layout built around a list or a string raises `AttributeError` -- exit 3
    # -- at the first binding check. The schema stops it on disk; this stops it for every layout
    # built in memory, which is the half a schema cannot reach.
    manifest = minimal_valid_session()
    manifest["plan_binding"]["content_hashes"] = recorded

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"
    assert "plan_binding.content_hashes" in caught.value.issue.message


def test_load_layout_refuses_a_manifest_whose_content_hashes_keys_are_all_non_strings(tmp_path):
    # The reachable spelling, and again the one the canonical-JSON guard does not catch on its own:
    # uniformly non-string keys order fine under `json.dumps(sort_keys=True)`.
    manifest = minimal_valid_session()
    manifest["plan_binding"]["content_hashes"] = {1: "sha256:" + "a" * 64}
    _write_manifest(tmp_path, manifest)

    with pytest.raises(WorkbenchError) as caught:
        _load_layout(tmp_path)

    assert caught.value.issue.code == "workspace-manifest-invalid"


@pytest.mark.parametrize("field", ["plan_binding", "objects", "last_operation"])
def test_from_manifest_refuses_a_field_that_is_not_a_mapping(tmp_path, field):
    manifest = minimal_valid_session()
    manifest[field] = ["not", "a", "mapping"]

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"
    assert field in caught.value.issue.message


@pytest.mark.parametrize("session_id", ["", 7, None, ["ses-1"]])
def test_from_manifest_refuses_a_session_id_that_is_not_a_non_empty_string(tmp_path, session_id):
    manifest = minimal_valid_session()
    manifest["session_id"] = session_id

    with pytest.raises(WorkbenchError) as caught:
        SessionLayout.from_manifest(tmp_path, manifest)

    assert caught.value.issue.code == "workspace-manifest-invalid"


def test_from_manifest_refuses_the_first_of_several_wrong_fields(tmp_path):
    # Every field is wrong at first. Each refusal is answered by correcting that field alone, so the
    # next one shows which field is checked next.
    valid = minimal_valid_session()
    manifest = {
        **valid,
        "session_version": "one",
        "session_id": "",
        "status": "archived",
        "plan_binding": [],
        "objects": [],
        "last_operation": [],
    }
    unsupported = SESSION_VERSION + 1
    hashes = {**valid["plan_binding"], "content_hashes": []}
    hash_keys = {**valid["plan_binding"], "content_hashes": {1: "sha256:" + "a" * 64}}
    invalid = "workspace-manifest-invalid"
    in_order = [
        (invalid, "session_version must be an integer", "session_version", unsupported),
        (
            "unsupported-workspace-version",
            f"session_version {unsupported} is not supported",
            "session_version",
            valid["session_version"],
        ),
        (invalid, "session_id must be a non-empty string", "session_id", valid["session_id"]),
        ("unknown-workspace-status", "session status 'archived'", "status", valid["status"]),
        (invalid, "plan_binding must be a mapping", "plan_binding", hashes),
        (invalid, "plan_binding.content_hashes must be a mapping", "plan_binding", hash_keys),
        (
            invalid,
            "every session plan_binding.content_hashes key",
            "plan_binding",
            valid["plan_binding"],
        ),
        (invalid, "session objects must be a mapping", "objects", {1: "declarations/x.json"}),
        (invalid, "every session objects key", "objects", valid["objects"]),
        (invalid, "last_operation must be a mapping", "last_operation", valid["last_operation"]),
    ]

    for code, message, field, corrected in in_order:
        with pytest.raises(WorkbenchError) as caught:
            SessionLayout.from_manifest(tmp_path, manifest)
        assert caught.value.issue.code == code
        assert caught.value.issue.message.startswith(message)
        manifest[field] = corrected

    assert SessionLayout.from_manifest(tmp_path, manifest).session_id == valid["session_id"]


def test_the_layout_names_the_session_repair_verb_rather_than_the_workspaces():
    # The shared commit protocol's `unaudited-prior-operation` refusal instructs the assessor, and
    # telling the holder of a session to run the workspace's repair would send them to a command
    # that does not apply to their root.
    assert SessionLayout.root_noun == "session"
    assert SessionLayout.repair_command == "xavet session repair --confirm"


# --------------------------------------------------------------------------
# The record kinds' storage home, named at the bottom of the stack (M3A-2b Task 2)
# --------------------------------------------------------------------------


def test_init_creates_a_directory_for_every_record_kind_this_milestone_writes():
    """`checkpoints/`, `resolutions/` and `gates/` join the five M3A-1 and M3A-2a created, with
    `audit` still last. Named here, at the bottom of the stack, rather than by whichever service
    happens to write first: a category invented ad hoc in a service is a storage layout with as
    many spellings as there are writers."""
    assert assessment_session.SESSION_SUBDIRECTORIES == (
        "participants",
        "declarations",
        "trials",
        "evidence",
        "checkpoints",
        "resolutions",
        "gates",
        # M3C Task 5.
        "comparisons",
        "audit",
    )


def test_every_category_constant_names_a_directory_init_creates():
    """The other half of the pairing: a `*_CATEGORY` naming a directory `session init` does not
    create would put tracked objects somewhere `session validate` reports as missing."""
    categories = {
        assessment_session.PARTICIPANTS_CATEGORY,
        assessment_session.DECLARATIONS_CATEGORY,
        assessment_session.TRIALS_CATEGORY,
        assessment_session.EVIDENCE_CATEGORY,
        assessment_session.CHECKPOINTS_CATEGORY,
        assessment_session.RESOLUTIONS_CATEGORY,
        assessment_session.GATES_CATEGORY,
        assessment_session.COMPARISONS_CATEGORY,
    }
    assert categories <= set(assessment_session.SESSION_SUBDIRECTORIES)


def test_the_two_checkpoint_kinds_share_one_category_and_are_told_apart_by_their_ids():
    """One `checkpoints/` directory holds both kinds, because both are checkpoints and a reader
    looking for "the checkpoints of this session" should find them in one place. What tells them
    apart is the identifier namespace the object name carries -- `icp-` for the session's
    manifest-backed input checkpoint, `chk-` for a procedural control-point outcome -- which is a
    distinction the two prefixes already make unrepresentable to confuse.

    **And one directory has one name.** The second constant M3A-2b's Task 2 declared beside this one
    is gone: two names holding one string put a rule in two places with nothing holding them equal,
    and a call site that picked the wrong one was undetectable. This asserts the survivor, and that
    no second one has come back."""
    assert assessment_session.CHECKPOINTS_CATEGORY == "checkpoints"
    assert not hasattr(assessment_session, "INPUT_CHECKPOINTS_CATEGORY")
    assert assessment_session.INPUT_CHECKPOINT_ID_PREFIX == "icp-"


def test_the_input_checkpoint_schema_and_status_constants_are_the_ones_the_schema_documents():
    assert assessment_session.INPUT_CHECKPOINT_SCHEMA_NAME == "input-checkpoint-record"
    assert assessment_session.INPUT_CHECKPOINT_IN_PROGRESS_STATUS == "in-progress"
    assert assessment_session.INPUT_CHECKPOINT_CLOSED_STATUS == "closed"
    assert assessment_session.INPUT_CHECKPOINT_STATUS_VALUES == frozenset({"in-progress", "closed"})


def test_the_input_checkpoint_status_set_carries_no_third_state():
    """No `abandoned` and no `reopened`: a checkpoint that must be re-run is a **new** record
    carrying `supersedes`, because nothing is ever deleted and an earlier audit entry names the
    bytes of the one it supersedes."""
    assert len(assessment_session.INPUT_CHECKPOINT_STATUS_VALUES) == 2


def test_the_input_checkpoint_object_name_is_composed_from_the_two_prefixes():
    name = assessment_session._input_checkpoint_object_name("icp-" + "a" * 32)
    assert name == "checkpoint-icp-" + "a" * 32


def test_the_object_name_recognizer_is_derived_from_the_naming_rule():
    """A naming rule and its recognizer that drift apart make a record writable and then invisible
    to every read over the set -- the reason `_is_trial_object_name` and
    `_is_evidence_object_name` are each derived from their own composer."""
    identifier = "icp-" + "b" * 32
    assert assessment_session._is_input_checkpoint_object_name(
        assessment_session._input_checkpoint_object_name(identifier)
    )


@pytest.mark.parametrize(
    "name",
    [
        "checkpoint-chk-" + "0" * 32,
        "trial-tri-" + "0" * 32,
        "evidence-evi-" + "0" * 32,
        "participant_register",
        "icp-" + "0" * 32,
        "",
    ],
)
def test_the_recognizer_refuses_every_other_slot_in_the_session(name):
    """Including a *procedural* checkpoint's slot, which shares the `checkpoints/` category and the
    `checkpoint-` object prefix: the `icp-` half of the composed name is what separates them, so a
    recognizer that looked at the object prefix alone would hand a reader over input checkpoints a
    record that is not one."""
    assert not assessment_session._is_input_checkpoint_object_name(name)


def test_tracks_input_checkpoint_is_false_on_a_session_tracking_none(tmp_path):
    layout = _layout(tmp_path)
    assert not session_manifest._tracks_input_checkpoint(layout, "icp-" + "c" * 32)


def test_tracks_input_checkpoint_is_true_once_the_slot_is_tracked(tmp_path):
    identifier = "icp-" + "d" * 32
    layout = _layout(
        tmp_path,
        objects={
            assessment_session._input_checkpoint_object_name(identifier): (
                "checkpoints/input-checkpoint-abc.json"
            )
        },
    )
    assert session_manifest._tracks_input_checkpoint(layout, identifier)


def test_tracks_input_checkpoint_refuses_a_procedural_checkpoint_id(tmp_path):
    """The two namespaces are disjoint, and this is where that becomes a *check* rather than a
    convention: a `chk-` id handed to the input-checkpoint lookup resolves to nothing, whatever the
    session happens to track."""
    identifier = "chk-" + "e" * 32
    layout = _layout(
        tmp_path,
        objects={"checkpoint-" + identifier: "checkpoints/checkpoint-abc.json"},
    )
    assert not session_manifest._tracks_input_checkpoint(layout, identifier)


# --------------------------------------------------------------------------
# The procedural checkpoint's naming family (M3A-2b Task 3)
# --------------------------------------------------------------------------


def test_the_checkpoint_record_schema_and_id_constants_are_the_ones_the_schema_documents():
    """`chk-` is inherited rather than chosen: M3A-2a pinned it in
    `trial-execution-record.schema.json`'s `checkpoint_refs` and
    `evidence-intake-record.schema.json`'s `binding.checkpoint_ref`, and both mean *the
    control-point outcome this trial reached / this evidence was collected for*."""
    assert assessment_session.CHECKPOINT_RECORD_SCHEMA_NAME == "checkpoint-record"
    assert assessment_session.CHECKPOINT_ID_PREFIX == "chk-"


def test_the_checkpoint_object_name_is_composed_from_the_two_prefixes():
    name = assessment_session._checkpoint_object_name("chk-" + "a" * 32)
    assert name == "checkpoint-chk-" + "a" * 32


def test_the_two_checkpoint_kinds_compose_one_shared_object_prefix_and_not_two():
    """The `checkpoints/` category has exactly one object-name prefix, and each kind's name is that
    prefix composed with its own identifier namespace. A second `checkpoint-` constant would be a
    naming rule with two spellings -- and the one that was not changed would keep writing records
    the recognizers no longer find."""
    shared = assessment_session._CHECKPOINT_OBJECT_PREFIX
    assert assessment_session._checkpoint_object_name("chk-" + "a" * 32).startswith(shared)
    assert assessment_session._input_checkpoint_object_name("icp-" + "a" * 32).startswith(shared)
    duplicates = [
        name
        for name in dir(assessment_session)
        if name.endswith("_OBJECT_PREFIX") and getattr(assessment_session, name) == shared
    ]
    assert duplicates == ["_CHECKPOINT_OBJECT_PREFIX"], duplicates


def test_the_checkpoint_recognizer_is_derived_from_the_naming_rule():
    """A naming rule and its recognizer that drift apart make a record writable and then invisible
    to every read over the set."""
    identifier = "chk-" + "b" * 32
    assert assessment_session._is_checkpoint_object_name(
        assessment_session._checkpoint_object_name(identifier)
    )


@pytest.mark.parametrize(
    "name",
    [
        "checkpoint-icp-" + "0" * 32,
        "trial-tri-" + "0" * 32,
        "evidence-evi-" + "0" * 32,
        "participant_register",
        "chk-" + "0" * 32,
        "",
    ],
)
def test_the_checkpoint_recognizer_refuses_every_other_slot_in_the_session(name):
    """Including the input checkpoint's slot, which shares the `checkpoints/` category and the
    `checkpoint-` object prefix: the `chk-` half of the composed name is what separates them, and
    a recognizer that tested the object prefix alone would hand a reader over control-point
    outcomes the session's manifest-backed input inventory."""
    assert not assessment_session._is_checkpoint_object_name(name)


def test_tracks_checkpoint_is_false_on_a_session_tracking_none(tmp_path):
    layout = _layout(tmp_path)
    assert not session_manifest._tracks_checkpoint(layout, "chk-" + "c" * 32)


def test_tracks_checkpoint_is_true_once_the_slot_is_tracked(tmp_path):
    identifier = "chk-" + "d" * 32
    layout = _layout(
        tmp_path,
        objects={
            assessment_session._checkpoint_object_name(identifier): (
                "checkpoints/checkpoint-abc.json"
            )
        },
    )
    assert session_manifest._tracks_checkpoint(layout, identifier)


def test_tracks_checkpoint_refuses_an_input_checkpoint_id(tmp_path):
    """The mirror of `test_tracks_input_checkpoint_refuses_a_procedural_checkpoint_id`, and the
    reason both lookups compose the identifier prefix rather than testing membership alone: an
    `icp-` id handed to the procedural lookup resolves to nothing, whatever the session tracks.
    `evidence_service` existence-checks a `binding.checkpoint_ref` through this function (Task 12),
    so a lookup that accepted the input checkpoint would let an intake bind to a record that is not
    a control-point outcome at all."""
    identifier = "icp-" + "e" * 32
    layout = _layout(
        tmp_path,
        objects={"checkpoint-" + identifier: "checkpoints/input-checkpoint-abc.json"},
    )
    assert not session_manifest._tracks_checkpoint(layout, identifier)


# --------------------------------------------------------------------------
# The resolution's and the gate record's naming families (M3A-2b Task 4)
# --------------------------------------------------------------------------


def test_the_resolution_schema_and_id_constants_are_the_ones_the_schema_documents():
    """`res-` is inherited rather than chosen: `checkpoint-record.schema.json` fixed the pattern in
    its `resolution_refs` one task before the record existed, exactly as M3A-2a fixed `chk-`."""
    assert assessment_session.RESOLUTION_SCHEMA_NAME == "evidence-resolution-record"
    assert assessment_session.RESOLUTION_ID_PREFIX == "res-"


def test_the_gate_record_schema_and_id_constants_are_the_ones_the_schema_documents():
    assert assessment_session.GATE_RECORD_SCHEMA_NAME == "gate-execution-record"
    assert assessment_session.GATE_RECORD_ID_PREFIX == "gob-"


def test_the_resolution_and_gate_object_names_are_composed_from_their_own_prefixes():
    """Each kind has its own category and therefore its own object prefix -- unlike the two
    checkpoint kinds, which share one because they share `checkpoints/`. The whole identifier is
    carried rather than a slug of it, for the reason `_trial_object_name` gives: a minted prefix +
    32 hex id already satisfies `storage`'s object-name rule without hashing."""
    assert assessment_session._resolution_object_name("res-" + "a" * 32) == (
        "resolution-res-" + "a" * 32
    )
    assert assessment_session._gate_record_object_name("gob-" + "a" * 32) == "gate-gob-" + "a" * 32


@pytest.mark.parametrize(
    ("composer", "recognizer", "identifier"),
    [
        (
            assessment_session._resolution_object_name,
            assessment_session._is_resolution_object_name,
            "res-" + "b" * 32,
        ),
        (
            assessment_session._gate_record_object_name,
            assessment_session._is_gate_record_object_name,
            "gob-" + "b" * 32,
        ),
    ],
    ids=["resolution", "gate"],
)
def test_each_recognizer_is_derived_from_its_own_naming_rule(composer, recognizer, identifier):
    """A naming rule and its recognizer that drift apart make a record writable and then invisible
    to every read over the set -- the reason `_is_trial_object_name` and `_is_evidence_object_name`
    are each derived from their own composer."""
    assert recognizer(composer(identifier))


@pytest.mark.parametrize(
    "name",
    [
        "checkpoint-chk-" + "0" * 32,
        "checkpoint-icp-" + "0" * 32,
        "gate-gob-" + "0" * 32,
        "trial-tri-" + "0" * 32,
        "evidence-evi-" + "0" * 32,
        "participant_register",
        "res-" + "0" * 32,
        "",
    ],
)
def test_the_resolution_recognizer_refuses_every_other_slot_in_the_session(name):
    assert not assessment_session._is_resolution_object_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "checkpoint-chk-" + "0" * 32,
        "checkpoint-icp-" + "0" * 32,
        "resolution-res-" + "0" * 32,
        "trial-tri-" + "0" * 32,
        "evidence-evi-" + "0" * 32,
        "participant_register",
        "gob-" + "0" * 32,
        "",
    ],
)
def test_the_gate_recognizer_refuses_every_other_slot_in_the_session(name):
    assert not assessment_session._is_gate_record_object_name(name)


def test_tracks_resolution_is_false_on_a_session_tracking_none(tmp_path):
    layout = _layout(tmp_path)
    assert not session_manifest._tracks_resolution(layout, "res-" + "c" * 32)


def test_tracks_resolution_is_true_once_the_slot_is_tracked(tmp_path):
    identifier = "res-" + "d" * 32
    layout = _layout(
        tmp_path,
        objects={
            assessment_session._resolution_object_name(identifier): (
                "resolutions/resolution-abc.json"
            )
        },
    )
    assert session_manifest._tracks_resolution(layout, identifier)


def test_no_tracker_exists_for_the_gate_records(tmp_path):
    """The gate records have a composer and a recognizer and deliberately **no** tracker.

    A `_tracks_*` helper answers the one question a verb citing that kind's id asks of the manifest
    -- and nothing cites a `gob-` id: a gate determination rests on checkpoints and evidence and is
    rested on by nothing. The helper M3A-2b's Task 4 wrote for symmetry had no production caller and
    was removed; this states the asymmetry so a later reader does not put it back for the shape of
    it. `_is_gate_record_object_name` stays, because `load_gate_records_with_failures` sweeps the
    category with it."""
    layout = _layout(
        tmp_path,
        objects={
            assessment_session._gate_record_object_name("gob-" + "d" * 32): "gates/gate-abc.json"
        },
    )
    assert not hasattr(session_manifest, "_tracks_gate_record")
    assert assessment_session._is_gate_record_object_name(
        assessment_session._gate_record_object_name("gob-" + "d" * 32)
    )
    assert layout.objects


@pytest.mark.parametrize(
    ("tracker", "foreign"),
    [
        (session_manifest._tracks_resolution, "chk-" + "e" * 32),
        (session_manifest._tracks_checkpoint, "res-" + "e" * 32),
    ],
    ids=["resolution-refuses-a-checkpoint-id", "checkpoint-refuses-a-resolution-id"],
)
def test_each_tracker_refuses_an_identifier_from_another_namespace(tmp_path, tracker, foreign):
    """The five record kinds live in three categories and four object prefixes, and every lookup
    composes its own identifier prefix rather than testing membership alone -- so an id from
    another namespace resolves to nothing, whatever the session happens to track. That is what lets
    `evidence_service` existence-check a `binding.checkpoint_ref` (Task 12) without ever accepting a
    record that is not a control-point outcome."""
    layout = _layout(
        tmp_path,
        objects={
            "resolution-" + foreign: "resolutions/x.json",
            "checkpoint-" + foreign: "checkpoints/x.json",
        },
    )
    assert not tracker(layout, foreign)


def test_the_five_record_kinds_compose_distinct_object_names_no_recognizer_shares():
    """Four prefixes for five kinds, and the one that is shared is shared on purpose: the two
    checkpoint kinds compose `checkpoint-` with their own identifier namespaces. Every other kind
    has its own, so no two composed names can collide and no recognizer can claim a record it does
    not own."""
    names = {
        "input checkpoint": assessment_session._input_checkpoint_object_name("icp-" + "a" * 32),
        "checkpoint": assessment_session._checkpoint_object_name("chk-" + "a" * 32),
        "resolution": assessment_session._resolution_object_name("res-" + "a" * 32),
        "gate": assessment_session._gate_record_object_name("gob-" + "a" * 32),
        "trial": assessment_session._trial_object_name("tri-" + "a" * 32),
    }
    assert len(set(names.values())) == len(names)
    recognizers = (
        assessment_session._is_input_checkpoint_object_name,
        assessment_session._is_checkpoint_object_name,
        assessment_session._is_resolution_object_name,
        assessment_session._is_gate_record_object_name,
    )
    for recognizer in recognizers:
        claimed = [kind for kind, name in names.items() if recognizer(name)]
        assert len(claimed) == 1, (recognizer.__name__, claimed)
