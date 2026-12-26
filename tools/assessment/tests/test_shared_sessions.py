"""The guard on the directories that the session-scoped fixtures share (`_report_session._left_alone`)."""

from __future__ import annotations

import pytest

from tools.assessment.tests._report_session import _left_alone


@pytest.fixture
def shared(tmp_path):
    """Two directories, as a fixture that hands out more than one would name them."""
    for name in ("first", "second"):
        (tmp_path / name / "objects").mkdir(parents=True)
        (tmp_path / name / "objects" / "record.json").write_text("{}", encoding="utf-8")
    return tmp_path / "first", tmp_path / "second"


def test_a_directory_left_alone_passes(shared):
    value = object()
    assert list(_left_alone(value, *shared)) == [value]


@pytest.mark.parametrize(
    "change, name",
    [
        (lambda root: (root / "objects/record.json").write_text("[]"), "objects/record.json"),
        (lambda root: (root / "objects/added.json").write_text("{}"), "objects/added.json"),
        (lambda root: (root / "objects/record.json").unlink(), "objects/record.json"),
    ],
    ids=["changed", "added", "removed"],
)
@pytest.mark.parametrize("which", [0, 1])
def test_a_directory_a_test_changed_fails_and_names_the_file(shared, which, change, name):
    guard = _left_alone(None, *shared)
    next(guard)
    change(shared[which])
    with pytest.raises(AssertionError) as caught:
        next(guard)
    assert f"a test changed a shared directory: ['{shared[which].name}/{name}']" in str(
        caught.value
    )
