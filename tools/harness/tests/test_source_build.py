"""Tests of ``python -m tools.harness.source --build``: both files are written, or nothing is.

No test here needs the upstream archive or one of the two files. The extraction is replaced by a small
document of the shape the assembly relies on, and the pinned digests by those of the results. The real
digests are compared with the records that name them.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

import pytest
import yaml

from tools.harness import source, source_export, source_files
from tools.harness.tests._upstream_doubles import REFERENCE_PATH, REPO_ROOT

RECORD_PATH = (
    REPO_ROOT / "tools/assessment/fixtures/comparison-records/epb/known-good-export.record.yaml"
)

_SUBSET = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<AUTOSAR>\n  <AR-PACKAGES>\n'
    + source_export._DROPPED_OPEN
    + source_export._BLUEPRINT_TAG * source_export.DROPPED_BLUEPRINT_COUNT
    + "\n"
    + source_export._PACKAGE_CLOSE
    + "        <AR-PACKAGE>kept</AR-PACKAGE>\n  </AR-PACKAGES>\n</AUTOSAR>\n"
)


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class _Checkout:
    """A checkout without the two files, an archive, and what must be built from them."""

    def __init__(self, tmp_path: Path):
        self.root = tmp_path / "checkout"
        authored = self.root / source_export.AUTHORED_PATH
        authored.parent.mkdir(parents=True)
        shutil.copyfile(REPO_ROOT / source_export.AUTHORED_PATH, authored)
        self.archive = tmp_path / "AUTOSAR_MOD_AISpecification.zip"
        self.archive.write_bytes(b"the archive")
        subset = _SUBSET.encode("utf-8")
        export = source_export.build_known_good_export(subset, authored.read_bytes())
        self.subset = self.root / source_files.DERIVED_SUBSET.path
        self.export = self.root / source_files.KNOWN_GOOD_EXPORT.path
        self.contents = {self.subset: subset, self.export: export}

    def files(self) -> dict:
        """Every file but the authored document, with its content."""
        found = (path for path in self.root.rglob("*") if not path.is_dir())
        return {
            path: path.read_bytes()
            for path in found
            if path != self.root / source_export.AUTHORED_PATH
        }


@pytest.fixture
def checkout(tmp_path, monkeypatch) -> _Checkout:
    made = _Checkout(tmp_path)
    monkeypatch.setattr(source, "UPSTREAM_ZIP_SHA256", _digest(b"the archive"))
    monkeypatch.setattr(source, "_extract_from_archive", lambda archive: _SUBSET)
    for name, path in (("DERIVED_SUBSET", made.subset), ("KNOWN_GOOD_EXPORT", made.export)):
        file = getattr(source_files, name)
        monkeypatch.setattr(source_files, name, file._replace(sha256=_digest(made.contents[path])))
    return made


def test_the_pinned_digests_are_those_of_the_provenance_and_of_the_validation_record():
    provenance = (REFERENCE_PATH / source.PROVENANCE_RELATIVE_PATH).read_text(encoding="utf-8")
    record = yaml.safe_load(RECORD_PATH.read_text(encoding="utf-8"))
    export = source_files.KNOWN_GOOD_EXPORT

    assert (
        source._expected_checksum_from_provenance(provenance) == source_files.DERIVED_SUBSET.sha256
    )
    assert record["documents"][Path(export.path).name]["document_digest"] == export.sha256
    assert source_files.UPSTREAM_URL in provenance
    assert REPO_ROOT / source_files.DERIVED_SUBSET.path == (
        REFERENCE_PATH / source.DERIVED_SUBSET_RELATIVE_PATH
    )


def test_build_writes_both_files_and_says_so(checkout):
    result = source.build_files(checkout.archive, checkout.root)

    assert result.ok, result.message
    assert checkout.files() == checkout.contents
    for path, content in checkout.contents.items():
        assert f"wrote: {path} ({_digest(content)})" in result.message


def test_build_leaves_files_with_the_right_content_alone(checkout):
    assert source.build_files(checkout.archive, checkout.root).ok
    checkout.export.unlink()
    before = checkout.subset.stat()

    result = source.build_files(checkout.archive, checkout.root)

    assert result.ok, result.message
    assert f"already there: {checkout.subset}" in result.message
    assert f"wrote: {checkout.export}" in result.message
    assert checkout.files() == checkout.contents
    after = checkout.subset.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_build_refuses_a_missing_and_a_wrong_archive_and_names_the_right_one(checkout):
    absent = source.build_files(checkout.archive.with_name("absent.zip"), checkout.root)
    checkout.archive.write_bytes(b"another archive")
    wrong = source.build_files(checkout.archive, checkout.root)

    assert not absent.ok and "archive not found" in absent.message
    assert not wrong.ok and "refusing to build from it" in wrong.message
    assert _digest(b"another archive") in wrong.message
    for result in (absent, wrong):
        assert source_files.UPSTREAM_URL in result.message
    assert checkout.files() == {}


@pytest.mark.parametrize("name", ["subset", "export"])
@pytest.mark.parametrize("kind", ["file", "folder", "dangling link"])
def test_build_does_not_replace_what_it_did_not_write(checkout, name, kind):
    path = getattr(checkout, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "file":
        path.write_bytes(b"mine")
    elif kind == "folder":
        path.mkdir()
    else:
        path.symlink_to("nowhere")

    result = source.build_files(checkout.archive, checkout.root)

    assert not result.ok
    assert f"{path} is already there with other content" in result.message
    other = checkout.export if name == "subset" else checkout.subset
    assert not other.exists()
    if kind == "file":
        assert checkout.files() == {path: b"mine"}


@pytest.mark.parametrize("name", ["DERIVED_SUBSET", "KNOWN_GOOD_EXPORT"])
def test_build_refuses_a_result_with_another_digest(checkout, monkeypatch, name):
    file = getattr(source_files, name)._replace(sha256="0" * 64)
    monkeypatch.setattr(source_files, name, file)

    result = source.build_files(checkout.archive, checkout.root)

    assert not result.ok
    assert f"the built {file.path} hashes to" in result.message
    assert checkout.files() == {}


@pytest.mark.parametrize("failing", [1, 2])
@pytest.mark.parametrize("error", [OSError("no space left"), KeyboardInterrupt()])
def test_build_leaves_nothing_behind_when_a_write_fails(checkout, monkeypatch, failing, error):
    replace, calls = os.replace, []

    def fail(partial, path):
        calls.append(path)
        if len(calls) == failing:
            raise error
        replace(partial, path)

    monkeypatch.setattr(source.os, "replace", fail)

    if isinstance(error, OSError):
        result = source.build_files(checkout.archive, checkout.root)
        assert not result.ok and "no space left" in result.message
    else:
        with pytest.raises(KeyboardInterrupt):
            source.build_files(checkout.archive, checkout.root)

    assert len(calls) == failing
    assert checkout.files() == {}


def test_build_without_the_authored_document_is_a_refusal(checkout):
    (checkout.root / source_export.AUTHORED_PATH).unlink()

    result = source.build_files(checkout.archive, checkout.root)

    assert not result.ok
    assert source_export.AUTHORED_PATH in result.message
    assert checkout.files() == {}


def test_the_command_builds_in_this_checkout_only(checkout, monkeypatch, capsys):
    calls = []

    def build(archive):
        calls.append(archive)
        return source.VerifyResult(False, "refused")

    monkeypatch.setattr(source, "build_files", build)

    assert source._cli(["--build", str(checkout.archive)]) == 1
    assert calls == [checkout.archive]
    assert capsys.readouterr().out == "[FAIL] refused\n"

    for argv in (
        [str(REFERENCE_PATH), "--build", str(checkout.archive)],
        ["--build", str(checkout.archive), "--out", "x.arxml"],
        ["--build", str(checkout.archive), "--verify-upstream", str(checkout.archive)],
    ):
        with pytest.raises(SystemExit) as raised:
            source._cli(argv)
        assert raised.value.code == 2, argv
    assert len(calls) == 1


def test_an_empty_archive_path_is_refused_and_does_not_start_another_check(capsys):
    """What a shell passes for a variable that is not set."""
    assert source._cli(["--build", ""]) == 1

    assert capsys.readouterr().out.startswith("[FAIL] upstream archive not found")


def test_the_message_for_an_absent_file_names_the_archive_and_the_command():
    message = source_files.missing_message("some/file.arxml")

    assert message.startswith("some/file.arxml is missing")
    assert source_files.UPSTREAM_URL in message
    assert "python -m tools.harness.source --build" in message
    assert "\n" not in message
