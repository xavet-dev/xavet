"""The two developer declarations under one `session declare`.

Two properties carry this module:

1. **Instruction sets are keyed by `ref`; the baseline is not.** A scope-resolved plan names a
   distinct instruction set per operation claim it produced a test case for -- the shipped
   `requirements-through-code` profile claims four operations and its plan's test cases name three
   of those instruction sets -- so a session that could hold only one `developer-instructions`
   declaration could not be conducted against that plan at all. A `configuration-baseline` has
   exactly one slot, because the trials of one session run against one baseline and a second would
   make it ambiguous which one an observation was recorded under. Replacement follows the key, not
   the kind.

2. **The bytes are copied in and hashed as bytes.** A developer's document is not required to be
   JSON -- a `Makefile`, a `.tar.gz`, a Markdown instruction sheet -- and what has to be reproducible
   about it is the byte sequence the assessor was handed. A hash recorded beside a `locator`
   pointing at a machine the assessor does not control could only be asserted; this one is checked
   on every read.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from tools.assessment import schema
from tools.assessment.tests import _workbench_fixtures
from tools.assessment.tests._session_records import ACTOR, _session
from tools.assessment.workbench import (
    assessment_session,
    declaration_service,
    participant_service,
    session_declarations,
    session_manifest,
    session_view_service,
    storage,
)
from tools.assessment.workbench.errors import WorkbenchError

MARKDOWN = b"# Create an ARXML\n\n1. Open the project\n2. Add a component\n"
BINARY = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03tarball-ish\x00\xff"
MAKEFILE = b"all:\n\tgenerate --arxml\n"

#: The shipped plan whose test cases this module reads its instruction-set refs from. The plan, not
#: the profile: a claim that resolved to a coverage gap produces no test case and so requires no
#: declaration, and reading the refs from the fixture is what keeps the two apart here.
_PLAN_FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "fixtures"
    / "assessment-plan"
    / "requirements-through-code.yaml"
)


def _file(tmp_path: Path, name: str, payload: bytes = MARKDOWN) -> Path:
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    path = incoming / name
    path.write_bytes(payload)
    return path


def _declarations(root: Path) -> dict:
    return session_declarations.load_declarations(session_manifest._load_layout(root))


# --------------------------------------------------------------------------
# Both kinds, and the raw-bytes path
# --------------------------------------------------------------------------


def test_a_configuration_baseline_is_recorded(tmp_path):
    root = _session(tmp_path)
    source = _file(tmp_path, "baseline.json", b'{"toolchain": "1.4.2"}')

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=source, actor=ACTOR
    )

    assert result.ok, result.to_json()
    assert result.data["kind"] == "configuration-baseline"
    assert result.data["ref"] is None
    assert result.data["replaced"] is False
    assert _declarations(root)["configuration-baseline"]["locator"] == str(source)


def test_a_developer_instruction_set_is_recorded_under_its_ref(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root,
        kind="developer-instructions",
        ref="docs/dev/create-arxml.md",
        file=_file(tmp_path, "create-arxml.md"),
        actor=ACTOR,
    )

    assert result.ok, result.to_json()
    instructions = _declarations(root)["developer-instructions"]
    assert list(instructions) == ["docs/dev/create-arxml.md"]
    assert instructions["docs/dev/create-arxml.md"]["ref"] == "docs/dev/create-arxml.md"


def test_the_declaration_document_is_schema_valid(tmp_path):
    root = _session(tmp_path)
    declaration_service.declare(
        root,
        kind="developer-instructions",
        ref="docs/dev/edit-arxml.md",
        file=_file(tmp_path, "edit-arxml.md"),
        actor=ACTOR,
    )

    document = _declarations(root)["developer-instructions"]["docs/dev/edit-arxml.md"]
    validation = schema.validate_data(document, "session-declaration", source_label="<declaration>")

    assert validation.ok, validation.format_report()


@pytest.mark.parametrize(
    "name,payload",
    [
        ("create-arxml.md", MARKDOWN),
        ("baseline.tar.gz", BINARY),
        ("Makefile", MAKEFILE),
        ("README", b""),
    ],
)
def test_any_developer_file_is_stored_byte_identically(tmp_path, name, payload):
    # The proof that the raw-bytes store is what is used: none of these names is a slug, and two of
    # them are not JSON at all.
    root = _session(tmp_path)
    source = _file(tmp_path, name, payload)

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=source, actor=ACTOR
    )

    assert result.ok, result.to_json()
    stored = root / result.data["bytes_path"]
    assert storage.read_file_object(stored) == payload
    assert storage.file_content_hash(stored) == result.data["hash"]
    assert result.data["hash"] == storage.file_content_hash(source)


def test_the_recorded_hash_and_the_stored_bytes_come_from_one_read(tmp_path, monkeypatch):
    # `declaration.hash` and the stored object's own name are two statements that must be about the
    # same bytes -- and nothing ever compares them, because `read_file_object` verifies an object
    # against its own filename, which the *store's* read is what produced. Hashing the path and
    # then handing the path to the store would read the source twice, so a file edited in between
    # (a build still writing, a synced directory) would record a digest naming bytes the session
    # does not hold. Here every read of the source returns different bytes; one read is what makes
    # the two agree anyway.
    root = _session(tmp_path)
    source = _file(tmp_path, "baseline.json", b"first\n")
    reads = []
    read_bytes = Path.read_bytes

    def changing(self):
        payload = read_bytes(self)
        if Path(self) == source:
            reads.append(payload)
            source.write_bytes(b"changed-%d\n" % len(reads))
        return payload

    monkeypatch.setattr(Path, "read_bytes", changing)
    result = declaration_service.declare(
        root, kind="configuration-baseline", file=source, actor=ACTOR
    )
    monkeypatch.undo()

    assert result.ok, result.to_json()
    assert reads == [b"first\n"]
    stored = root / result.data["bytes_path"]
    assert storage.read_file_object(stored) == b"first\n"
    assert storage.file_content_hash(stored) == result.data["hash"]
    assert _declarations(root)["configuration-baseline"]["hash"] == result.data["hash"]


def test_the_locator_keeps_the_original_filename(tmp_path):
    # Provenance belongs in the locator; the stored object's own name carries only what the store
    # guarantees about it, which is why the suffix is always `.bin`.
    root = _session(tmp_path)
    source = _file(tmp_path, "Makefile", MAKEFILE)

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=source, actor=ACTOR
    )

    assert _declarations(root)["configuration-baseline"]["locator"] == str(source)
    assert Path(result.data["bytes_path"]).name.endswith(".bin")


def test_three_instruction_sets_with_three_refs_coexist(tmp_path):
    # The case a single-declaration design could not represent: a scope-resolved plan names one
    # instruction set per operation claim it produced a *test case* for, and the four test cases of
    # `requirements-through-code`'s plan name three distinct ones between them. Derived from that
    # fixture rather than typed out, because the distinction being exercised is the one a typed
    # list blurs: the profile also claims `docs/dev/edit-requirements.md`, which resolved to a
    # coverage gap and produced no test case, so this session need not declare it -- what a session
    # must declare is read from the plan, never from the profile (this module's own docstring).
    root = _session(tmp_path)
    plan = yaml.safe_load(_PLAN_FIXTURE.read_text(encoding="utf-8"))
    refs = sorted({case["developer_instructions_ref"] for case in plan["test_cases"]})

    assert len(refs) == 3
    assert "docs/dev/edit-requirements.md" not in refs

    for ref in refs:
        result = declaration_service.declare(
            root,
            kind="developer-instructions",
            ref=ref,
            file=_file(tmp_path, Path(ref).name),
            actor=ACTOR,
        )
        assert result.ok, result.to_json()
        assert result.data["replaced"] is False

    assert sorted(_declarations(root)["developer-instructions"]) == sorted(refs)


def test_a_baseline_and_instruction_sets_coexist(tmp_path):
    root = _session(tmp_path)
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )
    declaration_service.declare(
        root,
        kind="developer-instructions",
        ref="docs/dev/create-arxml.md",
        file=_file(tmp_path, "create-arxml.md"),
        actor=ACTOR,
    )

    declarations = _declarations(root)
    assert declarations["configuration-baseline"] is not None
    assert list(declarations["developer-instructions"]) == ["docs/dev/create-arxml.md"]


def test_declaring_moves_the_session_to_declaring(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )

    assert result.data["session"]["status"] == "declaring"


def test_the_audit_entry_names_the_kind_the_ref_and_the_hash(tmp_path):
    root = _session(tmp_path)

    declaration_service.declare(
        root,
        kind="developer-instructions",
        ref="docs/dev/create-arxml.md",
        file=_file(tmp_path, "create-arxml.md"),
        actor="assessor-recorder",
    )

    event = json.loads(_workbench_fixtures.read_audit_log_lines(root)[-1])
    assert event["event_type"] == "declaration-recorded"
    assert event["actor"] == "assessor-recorder"
    assert event["detail"]["kind"] == "developer-instructions"
    assert event["detail"]["ref"] == "docs/dev/create-arxml.md"
    assert event["detail"]["replaced"] is False


# --------------------------------------------------------------------------
# Replacement follows the key
# --------------------------------------------------------------------------


def test_redeclaring_the_baseline_supersedes_it(tmp_path):
    root = _session(tmp_path)
    first = declaration_service.declare(
        root,
        kind="configuration-baseline",
        file=_file(tmp_path, "baseline.json", b'{"toolchain": "1.4.2"}'),
        actor=ACTOR,
    )

    second = declaration_service.declare(
        root,
        kind="configuration-baseline",
        file=_file(tmp_path, "baseline.json", b'{"toolchain": "1.4.3"}'),
        actor=ACTOR,
    )

    assert second.ok, second.to_json()
    assert second.data["replaced"] is True
    assert second.data["declaration_id"] != first.data["declaration_id"]
    assert _declarations(root)["configuration-baseline"]["hash"] == second.data["hash"]


def test_redeclaring_one_ref_leaves_the_others_alone(tmp_path):
    root = _session(tmp_path)
    for ref in ("docs/dev/a.md", "docs/dev/b.md"):
        declaration_service.declare(
            root,
            kind="developer-instructions",
            ref=ref,
            file=_file(tmp_path, Path(ref).name),
            actor=ACTOR,
        )
    before = _declarations(root)["developer-instructions"]["docs/dev/b.md"]

    replaced = declaration_service.declare(
        root,
        kind="developer-instructions",
        ref="docs/dev/a.md",
        file=_file(tmp_path, "a.md", b"# corrected instructions\n"),
        actor=ACTOR,
    )

    assert replaced.data["replaced"] is True
    declarations = _declarations(root)["developer-instructions"]
    assert sorted(declarations) == ["docs/dev/a.md", "docs/dev/b.md"]
    assert declarations["docs/dev/b.md"] == before
    assert declarations["docs/dev/a.md"]["hash"] == replaced.data["hash"]


def test_a_superseded_declaration_is_orphaned_rather_than_deleted(tmp_path):
    # Deleting it would remove content an earlier audit entry names. It is referenced by nothing and
    # read by nothing, exactly as an interrupted write orphans an object.
    root = _session(tmp_path)
    first = declaration_service.declare(
        root,
        kind="configuration-baseline",
        file=_file(tmp_path, "baseline.json", b'{"toolchain": "1.4.2"}'),
        actor=ACTOR,
    )
    superseded_document = root / first.data["path"]
    superseded_bytes = root / first.data["bytes_path"]

    declaration_service.declare(
        root,
        kind="configuration-baseline",
        file=_file(tmp_path, "baseline.json", b'{"toolchain": "1.4.3"}'),
        actor=ACTOR,
    )

    assert superseded_document.is_file()
    assert superseded_bytes.is_file()
    layout = session_manifest._load_layout(root)
    assert layout.objects["configuration_baseline"] != first.data["path"]


# --------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------


def test_an_unknown_kind_is_refused(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root, kind="release-notes", file=_file(tmp_path, "x.md"), actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["declaration-kind-invalid"]
    assert session_manifest._load_layout(root).objects == {}


def test_developer_instructions_without_a_ref_is_refused(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root, kind="developer-instructions", file=_file(tmp_path, "x.md"), actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["declaration-ref-invalid"]
    assert session_manifest._load_layout(root).objects == {}


def test_a_configuration_baseline_with_a_ref_is_refused(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root,
        kind="configuration-baseline",
        ref="docs/dev/a.md",
        file=_file(tmp_path, "x.md"),
        actor=ACTOR,
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["declaration-ref-invalid"]
    assert session_manifest._load_layout(root).objects == {}


def test_an_unreadable_file_is_refused(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=tmp_path / "nowhere.json", actor=ACTOR
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["declaration-file-unreadable"]
    assert session_manifest._load_layout(root).objects == {}


def test_a_root_that_is_not_a_session_is_refused_without_creating_a_lock_file(tmp_path):
    (tmp_path / "elsewhere").mkdir()

    result = declaration_service.declare(
        tmp_path / "elsewhere",
        kind="configuration-baseline",
        file=_file(tmp_path, "baseline.json"),
        actor=ACTOR,
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["session-not-found"]
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_an_unusable_actor_is_refused(tmp_path):
    root = _session(tmp_path)

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=""
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["operation-invalid"]


# --------------------------------------------------------------------------
# Object naming and reading back
# --------------------------------------------------------------------------


def test_an_instruction_ref_never_composes_the_object_name(tmp_path):
    # A `ref` is developer-supplied text; an object name composes a path. So the key is hashed, and
    # the `ref` itself lives verbatim in the declaration document where a reader looks for it.
    root = _session(tmp_path)
    hostile = "../../etc/passwd"

    result = declaration_service.declare(
        root,
        kind="developer-instructions",
        ref=hostile,
        file=_file(tmp_path, "x.md"),
        actor=ACTOR,
    )

    assert result.ok, result.to_json()
    assert ".." not in result.data["object"]
    assert result.data["object"].startswith("developer_instructions_")
    assert _declarations(root)["developer-instructions"][hostile]["ref"] == hostile


def test_a_tampered_declaration_document_fails_the_hash_check(tmp_path):
    from tools.assessment.workbench.errors import WorkbenchError

    root = _session(tmp_path)
    result = declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )
    (root / result.data["path"]).write_text('{"kind": "configuration-baseline"}', encoding="utf-8")

    with pytest.raises(WorkbenchError) as caught:
        _declarations(root)

    assert caught.value.issue.code == "content-hash-mismatch"


def test_tampered_declaration_bytes_fail_on_read(tmp_path):
    from tools.assessment.workbench.errors import WorkbenchError

    root = _session(tmp_path)
    result = declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )
    stored = root / result.data["bytes_path"]
    stored.write_bytes(b"tampered")

    with pytest.raises(WorkbenchError) as caught:
        storage.read_file_object(stored)

    assert caught.value.issue.code == "content-hash-mismatch"


def test_load_declarations_is_empty_on_a_new_session(tmp_path):
    root = _session(tmp_path)

    declarations = _declarations(root)

    assert declarations == {"configuration-baseline": None, "developer-instructions": {}}


def test_an_unusable_actor_leaves_the_store_untouched(tmp_path):
    # The operation record is minted before either write, so a refusal that is really about the
    # actor happens while `declarations/` is still empty -- rather than after the bytes are copied
    # in, where it would both orphan an object and surface as a complaint about a *document* nobody
    # asked about.
    root = _session(tmp_path)

    result = declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=""
    )

    assert not result.ok
    assert [issue.code for issue in result.issues] == ["operation-invalid"]
    assert list((root / "declarations").iterdir()) == []
    assert session_manifest._load_layout(root).objects == {}


def test_an_unreadable_file_leaves_the_store_untouched(tmp_path):
    # Same ordering, and the reason the source is hashed before it is copied.
    root = _session(tmp_path)

    declaration_service.declare(
        root, kind="configuration-baseline", file=tmp_path / "nowhere.json", actor=ACTOR
    )

    assert list((root / "declarations").iterdir()) == []


# --------------------------------------------------------------------------
# A declaration document is validated on every read, not only on the write
# --------------------------------------------------------------------------


def _retrack(root: Path, name: str, document) -> None:
    """Write `document` as the tracked object `name` and point `session.yaml` at it.

    The shape every tamper below takes: the object is content-addressed, so its bytes match its own
    filename perfectly -- which is exactly the point. Content addressing proves that a file has not
    been edited since it was written; it can say nothing about whether the thing written was a
    declaration of this session at all.
    """
    path = storage.write_content_addressed_object(root / "declarations", name, document)
    manifest_path = root / assessment_session.SESSION_MANIFEST_NAME
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["objects"][name] = str(path.relative_to(root))
    manifest_path.write_text(yaml.safe_dump(manifest, sort_keys=True), encoding="utf-8")


def _valid_document(root: Path, **overrides) -> dict:
    document = {
        "declaration_id": "dec-" + "0" * 32,
        "session_id": session_manifest._load_layout(root).session_id,
        "kind": "configuration-baseline",
        "locator": "/incoming/baseline.json",
        "hash": "sha256:" + "0" * 64,
        "object": "configuration_baseline_bytes",
        "declared_by": ACTOR,
        "declared_at": "2026-08-22T10:00:00Z",
    }
    document.update(overrides)
    return document


def test_a_hash_valid_document_that_is_not_a_declaration_is_refused_not_a_crash(tmp_path):
    # A JSON *array* whose bytes match its own name: `document.get("kind")` would be an
    # `AttributeError` and reach the CLI as exit 3 -- "a genuine programming bug" -- for untrusted
    # root content.
    root = _session(tmp_path)
    _retrack(root, "configuration_baseline", ["not", "a", "declaration"])

    with pytest.raises(WorkbenchError) as caught:
        _declarations(root)

    assert caught.value.issue.code == "declaration-invalid"


def test_a_document_missing_the_field_it_is_keyed_by_is_refused_not_a_key_error(tmp_path):
    # `{"kind": "developer-instructions"}` with no `ref`: hash-valid, and a `KeyError` away from
    # exit 3.
    root = _session(tmp_path)
    name = assessment_session.declaration_object_name("developer-instructions", "docs/dev/x.md")
    _retrack(root, name, {"kind": "developer-instructions"})

    with pytest.raises(WorkbenchError) as caught:
        _declarations(root)

    assert caught.value.issue.code == "declaration-invalid"


def test_a_declaration_filed_in_another_declarations_slot_is_refused(tmp_path):
    # The slot is derived from `kind` and `ref`, so a document moved between slots would supersede
    # a declaration it is not -- and a reader indexing by the document's own `ref` would report an
    # instruction set the session never declared under that reference.
    root = _session(tmp_path)
    declaration_service.declare(
        root,
        kind="developer-instructions",
        ref="docs/dev/one.md",
        file=_file(tmp_path, "one.md"),
        actor=ACTOR,
    )
    misplaced = assessment_session.declaration_object_name(
        "developer-instructions", "docs/dev/two.md"
    )
    _retrack(
        root,
        misplaced,
        _valid_document(root, kind="developer-instructions", ref="docs/dev/one.md"),
    )

    with pytest.raises(WorkbenchError) as caught:
        _declarations(root)

    assert caught.value.issue.code == "declaration-invalid"
    assert "slot" in caught.value.issue.message


def test_another_sessions_declaration_is_refused_even_though_it_hashes_perfectly(tmp_path):
    # The declaration's counterpart of `register-session-mismatch`: a document copied whole out of
    # another session verifies against its own name, and this session would then be reported as
    # conducted under a baseline nobody declared for it.
    root = _session(tmp_path)
    _retrack(root, "configuration_baseline", _valid_document(root, session_id="ses-" + "0" * 32))

    with pytest.raises(WorkbenchError) as caught:
        _declarations(root)

    assert caught.value.issue.code == "declaration-session-mismatch"


def test_every_recorded_declaration_names_the_session_it_was_recorded_in(tmp_path):
    root = _session(tmp_path)
    declaration_service.declare(
        root, kind="configuration-baseline", file=_file(tmp_path, "baseline.json"), actor=ACTOR
    )

    document = _declarations(root)["configuration-baseline"]

    assert document["session_id"] == session_manifest._load_layout(root).session_id


def test_show_reports_a_damaged_declaration_beside_what_survived(tmp_path):
    # The symmetric case of the damaged-register test in `test_session_diagnostics.py`: the view
    # substitutes the empty fallback for the declarations it could not read and still reports the
    # register and the session descriptor, because an assessor looking at a damaged session needs
    # to see the parts that survived.
    root = _session(tmp_path)
    participant_service.add_participant(
        root,
        participant=_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT,
        actor=ACTOR,
    )
    _retrack(root, "configuration_baseline", ["not", "a", "declaration"])

    view = session_view_service.get_session_view(root)

    assert [issue.code for issue in view.issues] == ["declaration-invalid"]
    assert view.data["declarations"] == {
        "configuration-baseline": None,
        "developer-instructions": {},
    }
    assert (
        view.data["participants"]["participants"][0]["id"]
        == (_workbench_fixtures.DEFAULT_SESSION_PARTICIPANT["id"])
    )


def test_the_keyed_object_name_carries_the_whole_digest(tmp_path):
    # Truncated, two distinct refs colliding on the kept prefix would silently share one slot, one
    # superseding the other.
    name = assessment_session.declaration_object_name("developer-instructions", "docs/dev/x.md")

    assert len(name) == len("developer_instructions_") + 64
    assert name != assessment_session.declaration_object_name(
        "developer-instructions", "docs/dev/y.md"
    )
