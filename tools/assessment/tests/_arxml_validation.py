"""The document and the runs that the `test_arxml_schema_validation*.py` files share."""

from __future__ import annotations

from pathlib import Path

from tools.assessment.arxml import schema_validation
from tools.assessment.tests import _arxml_doubles

ASSESSMENT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_FIXTURE_DIR = ASSESSMENT_DIR / "fixtures" / "arxml" / "schema"


def _document(
    tmp_path: Path,
    name: str = "candidate.arxml",
    text: str = _arxml_doubles.MINIMAL_ARXML,
) -> Path:
    return _arxml_doubles.document(tmp_path, name, text)


def _run(paths, *, schema_dir=None, entry=None, factory=None, require_root=None, **overrides):
    """`validate_documents` with the operator declaration supplied and no ambient environment.

    `environ={}` on purpose: a test that let the real environment through would pass or fail
    depending on whether the developer running it happens to have a licensed schema configured.
    """
    arguments = {**_arxml_doubles.DECLARED, **overrides}
    return schema_validation.validate_documents(
        paths,
        schema_dir=schema_dir,
        entry=entry,
        environ={},
        validator_factory=factory or _arxml_doubles.fake_factory(_arxml_doubles.no_errors),
        require_root=require_root,
        **arguments,
    )


def _self_contained_run(paths, *, factory=None, require_root=None):
    return _run(
        paths,
        schema_dir=SCHEMA_FIXTURE_DIR / "self-contained",
        entry="root.xsd",
        factory=factory,
        require_root=require_root,
    )
