# Contributing

The public repository is a copy. XAVET is developed in a private repository, and a script makes the copy
([About this copy](README.md#about-this-copy)). So a change made in the public repository would be lost with the next
copy.

- **Ideas, questions and defects:** open an issue on the [issues page](https://github.com/xavet-dev/xavet/issues) of
  the public repository. For a defect, say which commit you used, or on which day you downloaded the ZIP file. Say also
  what you did, what you expected and what happened. Do not attach licensed material, such as the AUTOSAR schema.
- **Vulnerabilities:** do not open an issue. [SECURITY.md](SECURITY.md) says how to report one.
- **Pull requests** are not accepted for now. Describe the change in an issue instead.

## Changing the code

This part is for somebody who changes the code, for example in a copy of their own. In the README,
[Installation](README.md#installation-and-a-first-command) says how to install XAVET, and
[Development](README.md#development) how to run the tests and the other checks.

`.github/workflows/ci.yml` is a GitHub Actions workflow with the same checks. It works only where GitHub Actions is
switched on. Anywhere else, do the checks by hand before you commit. It does not download the AUTOSAR archive: in the
public repository it skips the tests that need the
[files that you build yourself](README.md#two-files-that-you-build-yourself), and the check of the reference.

- **Dependencies:** change `pyproject.toml` and `requirements-dev.lock` together, then test on every Python version
  that the workflow lists.
- **Test files:** split a file of more than about 1500 lines by subject. `test_<module>.py` keeps its name and the core
  tests, and each other subject gets a `test_<module>_<topic>.py`.
- **Shared test code** is in the `_*.py` modules beside the tests; the first lines of each say what it holds. Look there
  before you write a helper. Keep the helpers of different subjects apart, and do not import from a `test_*.py` file.
- **Fixtures** that several modules use are in `conftest.py`, or in a `_*.py` module that `conftest.py` imports.
