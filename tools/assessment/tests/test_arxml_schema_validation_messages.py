"""Validation findings: what a validator's message cannot tell, and which messages may not escape.

**A validator's message may never reach a finding.** Validators report violations by quoting the
schema (`"value doesn't match any pattern of ['[A-Za-z][A-Za-z0-9_]*']"`), and that text is
licensed content that travels into reports and evidence bundles. The message is read *once*, at the
boundary, as the input to a classifier, and is never stored -- asserted with a fake validator
emitting a recognizable sentinel and a search for it through the serialized result.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import warnings
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tools.assessment.arxml import loading, schema_validation
from tools.assessment.tests import _arxml_doubles
from tools.assessment.tests._arxml_validation import (
    SCHEMA_FIXTURE_DIR,
    _document,
    _self_contained_run,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


# --------------------------------------------------------------------------
# The one distinction the message cannot make, made from the parent's content model instead.
# --------------------------------------------------------------------------


class _FakeDeclaration:
    """One element declaration in a content model, in the two attributes the classifier reads."""

    def __init__(self, name, max_occurs=1):
        self.name = name
        self.max_occurs = max_occurs


class _FakeModel:
    """A content model, in the one method the classifier reads."""

    def __init__(self, *declarations):
        self._declarations = declarations

    def iter_elements(self):
        return iter(self._declarations)


class _FakeChildrenError:
    """A refused child, in the shape `xmlschema` reports one.

    Deliberately not a subclass of anything: the classifier reads a foreign object defensively, and
    a double that inherited from the library's own class would prove that reading works only where
    the library is installed -- which is not where CI runs.
    """

    def __init__(self, elem, index, invalid_tag, validator, reason="Unexpected child."):
        self.elem = elem
        self.index = index
        self.invalid_tag = invalid_tag
        self.validator = validator
        self.reason = reason


def _parent(*tags):
    parent = ElementTree.Element("PARENT")
    for tag in tags:
        ElementTree.SubElement(parent, tag)
    return parent


def test_a_child_the_parents_model_never_declares_is_not_permitted_here():
    """The vocabulary's own words: *an element appears where the schema permits no such element*."""
    parent = _parent("A", "Z", "C")
    model = _FakeModel(_FakeDeclaration("A"), _FakeDeclaration("C"))
    error = _FakeChildrenError(parent, 1, "Z", model)

    assert schema_validation.classify_children_violation(error) == "element-not-permitted-here"


def test_a_declared_child_with_room_left_is_written_in_the_wrong_order():
    """The case this milestone got backwards: *a permitted element appears out of the order the
    schema declares for its siblings*.

    This is the `DESC` on a `COMPU-METHOD` in the committed reference verdict -- declared by the
    content model, written after `CATEGORY` instead of before it. Recorded as "not permitted", a
    repairer deletes it; recorded as "wrong order", they move it.
    """
    parent = _parent("A", "C", "B")
    error = _FakeChildrenError(
        parent,
        2,
        "B",
        _FakeModel(_FakeDeclaration("A"), _FakeDeclaration("B"), _FakeDeclaration("C")),
    )

    assert schema_validation.classify_children_violation(error) == "wrong-element-order"


def test_a_declared_child_whose_occurrences_are_used_up_is_not_permitted_here():
    """`maxOccurs` is part of "permits no such element *here*": once the document has written every
    occurrence the model allows, no position in this parent would accept another, so calling it
    misplaced would be as wrong as the inverted mapping was."""
    parent = _parent("A", "B", "C", "B")
    error = _FakeChildrenError(
        parent,
        3,
        "B",
        _FakeModel(_FakeDeclaration("A"), _FakeDeclaration("B"), _FakeDeclaration("C")),
    )

    assert schema_validation.classify_children_violation(error) == "element-not-permitted-here"


def test_an_unbounded_declaration_always_has_room_for_one_more():
    parent = _parent("A", "B", "B", "B")
    error = _FakeChildrenError(parent, 3, "B", _FakeModel(_FakeDeclaration("B", max_occurs=None)))

    assert schema_validation.classify_children_violation(error) == "wrong-element-order"


@pytest.mark.parametrize(
    "error",
    [
        _arxml_doubles.FakeError("missing required attribute 'uuid'"),
        _FakeChildrenError(_parent("A"), 0, "A", object()),
        _FakeChildrenError(_parent("A"), None, "A", _FakeModel(_FakeDeclaration("A"))),
        _FakeChildrenError(None, 0, "A", _FakeModel(_FakeDeclaration("A"))),
    ],
    ids=["not-about-a-child", "no-content-model", "no-index", "no-parent"],
)
def test_an_error_shape_the_structural_classifier_does_not_recognise_declines(error):
    """It declines rather than guessing, and the text patterns answer instead. Every attribute is
    read defensively because a validator error is a foreign object: another library, a test double
    or a future `xmlschema` need not carry any of them."""
    assert schema_validation.classify_children_violation(error) is None


def test_a_content_model_that_raises_while_being_read_declines_rather_than_propagating():
    """`blocked` is an answer and an exception is not, so a model this cannot read is one this
    cannot classify from -- never a failure escaping into a run."""

    class _ExplodingModel:
        def iter_elements(self):
            raise RuntimeError("the library changed its mind")

    error = _FakeChildrenError(_parent("A"), 0, "A", _ExplodingModel())

    assert schema_validation.classify_children_violation(error) is None


def test_no_validator_message_reaches_any_field_of_the_result(tmp_path):
    """Driven by a fake validator emitting a recognizable sentinel -- a string no part of this
    repository would otherwise produce -- and searched for through the *serialized* result, which is
    what actually travels into a record, a report and an evidence bundle.
    """
    sentinel = "LICENSED-SCHEMA-TEXT-3f9a2c"
    document = _document(tmp_path)

    def build_errors(root):
        return [
            _arxml_doubles.FakeError(
                f"element 'X' is not allowed, expected one of ({sentinel})", root
            ),
            _arxml_doubles.FakeError(f"{sentinel}: a phrasing the mapping cannot place", root),
        ]

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )
    outcome = run.documents[str(document)]

    assert outcome.outcome == "invalid"
    serialized = json.dumps(schema_validation.to_mapping(outcome), sort_keys=True)
    assert sentinel not in serialized
    assert sentinel not in repr(outcome)


def test_an_error_with_no_reason_is_classified_from_its_string_form_and_still_leaks_nothing(
    tmp_path,
):
    """The riskiest input the classifier has, and the one nothing drove.

    An error object without a `reason` has its whole `str()` read instead -- and a real validator's
    string form is the full report, schema quotation included. The kind still has to come out, and
    the text still has to stay behind.
    """
    sentinel = "LICENSED-SCHEMA-TEXT-3f9a2c"
    document = _document(tmp_path)

    def build_errors(root):
        return [
            _arxml_doubles.TextOnlyError(
                f"failed validating <Element> with XsdGroup({sentinel}): "
                "'OTHER' is not an element of the schema",
                root,
            )
        ]

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )
    outcome = run.documents[str(document)]
    (violation,) = outcome.violations

    assert violation.kind == "element-not-permitted-here"
    assert sentinel not in json.dumps(schema_validation.to_mapping(outcome), sort_keys=True)


def test_an_unmappable_error_becomes_unclassified_carrying_a_path_and_a_location(tmp_path):
    document = _document(tmp_path)

    def build_errors(root):
        return [
            _arxml_doubles.FakeError(
                "a phrasing no version of any validator has ever produced", root
            )
        ]

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )
    (violation,) = run.documents[str(document)].violations

    assert violation.kind == "unclassified"
    assert violation.path == "/AUTOSAR[1]"
    assert violation.location == loading.Location(2, 0)


def test_a_violation_is_addressed_by_the_structural_path_of_its_own_element(tmp_path):
    """The positional index is what makes the address unambiguous: the document below has two
    `AR-PACKAGE` siblings, and a path without an index could name either."""
    document = _document(tmp_path)

    def build_errors(root):
        second = root[0][1]
        return [_arxml_doubles.FakeError("'OTHER' is not an element of the schema", second)]

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )
    (violation,) = run.documents[str(document)].violations

    assert violation.path == "/AUTOSAR[1]/AR-PACKAGES[1]/AR-PACKAGE[2]"
    assert violation.kind == "element-not-permitted-here"
    assert violation.location == loading.Location(5, 4)


def test_violations_are_sorted_so_two_runs_agree(tmp_path):
    document = _document(tmp_path)

    def build_errors(root):
        packages = root[0]
        return [
            _arxml_doubles.FakeError("'OTHER' is not an element of the schema", packages[1]),
            _arxml_doubles.FakeError("missing required attribute 'uuid'", packages[0]),
            _arxml_doubles.FakeError("'extra' attribute not allowed for element", packages[0]),
        ]

    run = _self_contained_run(
        [document],
        factory=_arxml_doubles.fake_factory(build_errors),
        require_root=loading.ROOT_ELEMENT_NAME,
    )
    violations = run.documents[str(document)].violations

    assert [(v.path, v.kind) for v in violations] == sorted((v.path, v.kind) for v in violations)
    assert [v.kind for v in violations] == [
        "attribute-not-permitted",
        "required-attribute-missing",
        "element-not-permitted-here",
    ]


# --------------------------------------------------------------------------
# The validator's *second* voice: warnings, which no `try` can catch.
# --------------------------------------------------------------------------


#: The text a warning-emitting double interpolates, standing in for what `xmlschema` really puts in
#: these messages -- an `XsdElement`'s `repr`, a namespace URI, a location -- all of it read out of
#: the operator's licensed schema.
WARNING_SENTINEL = "LICENSED-SCHEMA-TEXT-WARNED-7c1e2a"


def _warning_factory(build_errors):
    """A factory that warns while building, returning a validator that warns while iterating.

    Both halves matter: `xmlschema` warns from the schema build (a failed import or redefine) and
    from validation (a non-equivalent type table), so a guard around only one of them would leave
    the channel open and a test driving only one of them would not notice.
    """

    def factory(schema_path):
        warnings.warn(f"Import of namespace failed: {WARNING_SENTINEL}", stacklevel=2)
        return _arxml_doubles.FakeValidator(build_errors)

    return factory


def _warning_then_one_violation(root):
    warnings.warn(
        f"Maybe a not equivalent type table between elements {WARNING_SENTINEL}", stacklevel=2
    )
    return [_arxml_doubles.FakeError("value doesn't match any pattern of ['[A-Za-z]']", root)]


def test_no_warning_from_the_validator_escapes_the_module(tmp_path):
    """`warnings.warn` is the channel a `try` cannot close.

    Python's default handler writes straight to stderr, so a warning raised while a schema is built
    or a document iterated reaches the CLI having passed through nothing this project wrote --
    and `xmlschema` interpolates its own schema objects into several of those messages. The
    recorder here would catch anything the module let through, and the filter snapshot is what says
    the boundary was *restored* rather than left clamped over the caller's own warnings.
    """
    document = _document(tmp_path)
    before = list(warnings.filters)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        run = _self_contained_run(
            [document],
            factory=_warning_factory(_warning_then_one_violation),
            require_root=loading.ROOT_ELEMENT_NAME,
        )

    assert [str(warning.message) for warning in caught] == []
    assert list(warnings.filters) == before
    outcome = run.documents[str(document)]
    assert outcome.outcome == "invalid"
    assert WARNING_SENTINEL not in json.dumps(schema_validation.to_mapping(outcome), sort_keys=True)
    assert WARNING_SENTINEL not in repr(run)


def test_no_warning_from_the_validator_reaches_a_real_processs_stderr(tmp_path):
    """The same property where it actually matters, in a process pytest is not managing.

    Pytest installs its own warning capture around every test, so an in-process assertion cannot by
    itself say what an operator's terminal would show. This drives the module in a child process
    under `-W always` -- the loudest setting there is -- and reads its streams.
    """
    script = tmp_path / "drive.py"
    script.write_text(
        "import warnings\n"
        "from pathlib import Path\n"
        "from tools.assessment.arxml import loading, schema_validation\n"
        "from tools.assessment.tests._arxml_doubles import FakeValidator\n"
        f"SENTINEL = {WARNING_SENTINEL!r}\n"
        "def build_errors(root):\n"
        "    warnings.warn('type table between elements ' + SENTINEL)\n"
        "    return []\n"
        "def factory(schema_path):\n"
        "    warnings.warn('Import of namespace failed: ' + SENTINEL)\n"
        "    return FakeValidator(build_errors)\n"
        "run = schema_validation.validate_documents(\n"
        f"    [{str(_document(tmp_path))!r}],\n"
        f"    schema_dir={str(SCHEMA_FIXTURE_DIR / 'self-contained')!r},\n"
        "    entry='root.xsd',\n"
        "    environ={},\n"
        "    validator_factory=factory,\n"
        "    require_root=loading.ROOT_ELEMENT_NAME,\n"
        f"    release={_arxml_doubles.DECLARED['release']!r},\n"
        f"    source_label={_arxml_doubles.DECLARED['source_label']!r},\n"
        ")\n"
        "print(next(iter(run.documents.values())).outcome)\n",
        encoding="utf-8",
    )

    # `PYTHONPATH` rather than the working directory: a script run by path puts its *own* directory
    # on `sys.path`, not the process's, so a child started from the repository root would still not
    # find this checkout's `tools` package.
    finished = subprocess.run(
        [sys.executable, "-W", "always", str(script)],
        cwd=str(REPO_ROOT),
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
        check=False,
    )

    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.strip() == "valid"
    assert WARNING_SENTINEL not in finished.stderr
    assert WARNING_SENTINEL not in finished.stdout
    assert finished.stderr == ""


def _logging_factory(build_errors):
    """A factory that *logs* while building, returning a validator that logs while iterating.

    Through `xmlschema`'s own logger, by name, because that is the logger a real release would use
    and the one the module's boundary knows about -- a test logging to some other name would assert
    nothing about the channel that is actually open.
    """

    def factory(schema_path):
        logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).warning(
            "Import of namespace failed: %s", WARNING_SENTINEL
        )
        return _arxml_doubles.FakeValidator(build_errors)

    return factory


def _logging_then_one_violation(root):
    logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).warning(
        "Maybe a not equivalent type table between elements %s", WARNING_SENTINEL
    )
    return [_arxml_doubles.FakeError("value doesn't match any pattern of ['[A-Za-z]']", root)]


def test_no_log_record_from_the_validator_escapes_the_module(tmp_path):
    """The validator's *other* unstoppable channel, and the one that leaks nothing today.

    `xmlschema` owns a `logging.getLogger("xmlschema")`. In a process that configured no logging --
    every run of this CLI -- `logging.lastResort` writes its WARNING and above straight to stderr,
    past everything this project wrote, exactly as `warnings.warn` does. No call on the build or
    validate path logs schema text in the version installed today, so this closes a channel rather
    than a leak; the point is that "today" is a fact about a dependency's source and not a property
    this module can assert.

    Asserted through a handler on the *root* logger: it catches anything the boundary let propagate,
    and its silence is also what says `lastResort` could not have fired -- the fallback only runs
    when no handler is found anywhere in the chain, and a `NullHandler` on the library's own logger
    is one. The before/after snapshot is what says the logger was restored rather than left clamped.
    """
    document = _document(tmp_path)
    logger = logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME)
    handlers_before = list(logger.handlers)
    propagate_before = logger.propagate
    escaped: list = []

    class _Recorder(logging.Handler):
        def emit(self, record):
            escaped.append(record.getMessage())

    recorder = _Recorder()
    root = logging.getLogger()
    root.addHandler(recorder)
    try:
        run = _self_contained_run(
            [document],
            factory=_logging_factory(_logging_then_one_violation),
            require_root=loading.ROOT_ELEMENT_NAME,
        )
    finally:
        root.removeHandler(recorder)

    assert escaped == []
    assert list(logger.handlers) == handlers_before
    assert logger.propagate is propagate_before
    assert run.documents[str(document)].outcome == "invalid"

    # Non-vacuous: the same two calls outside the boundary do reach the recorder.
    root.addHandler(recorder)
    try:
        _logging_factory(_logging_then_one_violation)(tmp_path)
        _logging_then_one_violation(None)
    finally:
        root.removeHandler(recorder)
    assert [message for message in escaped if WARNING_SENTINEL in message]


class _Recorder(logging.Handler):
    """A root-logger handler that keeps whatever the boundary let past it."""

    def __init__(self):
        super().__init__()
        self.messages: list = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def _boundary_state():
    """What the boundary is supposed to leave exactly as it found it."""
    logger = logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME)
    return list(logger.handlers), logger.propagate, list(warnings.filters)


def test_the_suppression_boundary_nests_and_restores_exactly_once():
    """The boundary genuinely nests -- `validate_documents` wraps the factory call and the default
    factory wraps the schema build inside it -- so an inner exit must not restore the outer entry's
    state early, and the outer exit must restore it once.

    The inner assertions are the load-bearing ones: a boundary that restored per entry rather than
    per outermost entry would leave `propagate` back at its original value, and the caller's warning
    filters back in place, while the schema build the outer entry was guarding is still running.
    """
    logger = logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME)
    handlers_before, propagate_before, filters_before = _boundary_state()

    with schema_validation._validator_warnings_silenced():
        installed = list(logger.handlers)
        assert len(installed) == len(handlers_before) + 1
        assert logger.propagate is False
        assert warnings.filters[0][0] == "ignore"
        with schema_validation._validator_warnings_silenced():
            # A nested entry installs nothing of its own: the suppression is already in force.
            assert list(logger.handlers) == installed
            assert logger.propagate is False
        # And it restores nothing on the way out, because the outer entry still owns the state.
        assert list(logger.handlers) == installed
        assert logger.propagate is False
        assert warnings.filters[0][0] == "ignore"

    assert list(logger.handlers) == handlers_before
    assert logger.propagate is propagate_before
    assert list(warnings.filters) == filters_before
    assert schema_validation._suppression_depth == 0


def test_a_second_thread_cannot_take_the_boundary_while_another_is_inside():
    """Everything the boundary adjusts is *process* state -- `warnings.filters` is a module-level
    list and the `xmlschema` logger is one shared object -- so two unserialized entries would
    interleave their save-and-restore pairs and the second one's exit would restore `propagate` and
    the caller's filters while the first is still iterating a document. Whatever the library said
    from that moment on would reach stderr, which is the one thing this milestone exists to prevent.

    "Nothing under `tools/assessment/` starts a thread today" is a fact about this repository's
    current callers, not a property the module can assert, and a leak visible only when an embedding
    process validates on two threads is exactly the kind no single-threaded test would show.

    The contention is deterministic rather than timed: the probe's non-blocking acquire cannot
    succeed while the main thread holds the boundary, and the thread that then enters for real
    cannot finish until the main thread has left it.
    """
    handlers_before, propagate_before, filters_before = _boundary_state()
    recorder = _Recorder()
    root = logging.getLogger()
    probed: list = []
    finished = threading.Event()

    def contend():
        # Not reentrant from *here*: the lock is held by another thread, so this must fail.
        taken = schema_validation._SUPPRESSION_LOCK.acquire(blocking=False)
        probed.append(taken)
        if taken:
            schema_validation._SUPPRESSION_LOCK.release()
        # Then enter for real. Under an unserialized boundary this exit would restore the state the
        # main thread is still relying on, and its sentinel below would escape.
        with schema_validation._validator_warnings_silenced():
            pass
        finished.set()

    thread = threading.Thread(target=contend)
    root.addHandler(recorder)
    try:
        with schema_validation._validator_warnings_silenced():
            thread.start()
            assert not finished.wait(timeout=1.0), "a second thread entered a held boundary"
            logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).warning(
                "Import of namespace failed: %s", WARNING_SENTINEL
            )
            warnings.warn(f"type table between elements {WARNING_SENTINEL}", stacklevel=2)
        assert finished.wait(timeout=10)
        thread.join(timeout=10)
    finally:
        root.removeHandler(recorder)

    assert probed == [False]
    assert not thread.is_alive()
    assert [message for message in recorder.messages if WARNING_SENTINEL in message] == []
    assert list(logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).handlers) == (
        handlers_before
    )
    assert logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).propagate is propagate_before
    assert list(warnings.filters) == filters_before
    assert schema_validation._suppression_depth == 0


def test_concurrent_runs_leak_nothing_and_leave_the_boundary_as_they_found_it(tmp_path):
    """The same property through the public entry point, on several threads at once.

    Each thread drives a whole `validate_documents` with a factory that warns *and* logs from both
    halves the library speaks from -- the schema build and the document iteration -- which is where
    an interleaved restore would let a sentinel through. It also says the serialization did not
    deadlock: the boundary nests on every one of these threads, so a non-reentrant lock would hang
    all of them.
    """
    documents = [_document(tmp_path, name=f"candidate-{index}.arxml") for index in range(4)]
    handlers_before, propagate_before, filters_before = _boundary_state()
    recorder = _Recorder()
    root = logging.getLogger()

    def noisy_factory(schema_path):
        warnings.warn(f"Import of namespace failed: {WARNING_SENTINEL}", stacklevel=2)
        logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).warning(
            "Import of namespace failed: %s", WARNING_SENTINEL
        )
        return _arxml_doubles.FakeValidator(_logging_then_one_violation)

    outcomes: list = []
    failures: list = []

    def validate(document):
        try:
            run = _self_contained_run(
                [document], factory=noisy_factory, require_root=loading.ROOT_ELEMENT_NAME
            )
            outcomes.append(run.documents[str(document)].outcome)
        except BaseException as exc:  # noqa: BLE001  # pragma: no cover - reported through the assertion below
            failures.append(repr(exc))

    threads = [threading.Thread(target=validate, args=(document,)) for document in documents]
    root.addHandler(recorder)
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
    finally:
        root.removeHandler(recorder)

    assert failures == []
    assert [thread for thread in threads if thread.is_alive()] == []
    assert sorted(outcomes) == ["invalid"] * len(documents)
    assert [message for message in recorder.messages if WARNING_SENTINEL in message] == []
    assert list(logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).handlers) == (
        handlers_before
    )
    assert logging.getLogger(schema_validation.VALIDATOR_LOGGER_NAME).propagate is propagate_before
    assert list(warnings.filters) == filters_before
    assert schema_validation._suppression_depth == 0
