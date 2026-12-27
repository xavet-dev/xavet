# XAVET

**XAVET** (*ZAV-et*) stands for **X-as-Code Assessment and Verification of Engineering Toolchains**. It is an
independent instrument for assessing a toolchain that claims to keep AUTOSAR engineering data as code, with or without
AI. It turns the claims of the toolchain's developer into a fixed test plan, records what an assessor did and saw,
compares exported ARXML files with a trusted reference, and derives verdicts from these records.

XAVET does not run the assessed toolchain: a person does, and records the result. It uses no language model, and nobody
can enter a verdict by hand.

The site of the project is <https://xavet.tarandevich.org/>.

## What works today, and what does not

**Release 0.1 is not out.** The program works from the first step to the report, but so far only on the example data in
this repository. No real toolchain has been assessed yet, and there is no package to download.

| Works | Does not work yet |
| --- | --- |
| A test plan from the profile of a toolchain, reviewed and frozen | A command that makes the reference input package for a new profile |
| A recorded session: people, trials, evidence, control points, gates | Assessment of any layer but the architecture. Trials of other layers can be recorded |
| Comparison of one exported ARXML file with the reference | Comparison of an architecture that is exported as several files |
| A verdict for one criterion, D1.2 (AUTOSAR architecture), and a report | Verdicts for the other criteria, and an overall decision |
| A check of ARXML files against your own copy of the official schema | |
| One trusted reference, an electric parking brake (EPB) in C and ARXML | A second reference |
| A VS Code extension that shows a workspace | Work in the extension: it only reads, and it shows no sessions |

The user guide [explains the terms](docs/user-guide.md#3-terms) and lists
[the limits](docs/user-guide.md#10-known-limits) that change how a report is read.

## Installation and a first command

First get the code, if you do not have it yet. Clone the public repository:

```sh
git clone https://github.com/xavet-dev/xavet.git
cd xavet/
```

Or download the ZIP file from [the page of the repository](https://github.com/xavet-dev/xavet). The ZIP file is enough
to use XAVET. The tests need a clone, because some of them call `git`.

You need Python 3.11 or newer; `python3 --version` shows what you have. The `python3` that Apple ships with macOS is
3.9, and pip refuses it at the last command below: `requires a different Python`. Install a newer Python and start with
it, for example `python3.11 -m venv --clear .venv`. `--clear` replaces a `.venv` that the old one made.

The commands are written for a POSIX shell, as on Linux and macOS. Go to the root directory of the repository, the one
that holds this file, and run:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --requirement requirements-dev.lock
python -m pip install --no-deps --no-build-isolation --editable .
```

This command shows what XAVET reads in an ARXML file of the reference, as a summary and then in full:

```sh
xavet arxml read --file reference/epb/arch/Epb_ConfigI_authored.arxml
xavet arxml read --file reference/epb/arch/Epb_ConfigI_authored.arxml --format json
```

Continue with the [user guide](docs/user-guide.md). It leads from an empty directory to a published report. If you use
the public repository, [build two files](#two-files-that-you-build-yourself) first.

## Two files that you build yourself

Two files are made from AUTOSAR material. The public repository does not hold them, and git ignores them there:

- `reference/epb/arch/Epb_ConfigI.arxml` is the part of the EPB reference that is extracted from an AUTOSAR example.
- `tools/assessment/fixtures/arxml/epb/known-good-export.arxml` is the architecture of the reference in one file. The
  user guide and the tests use it as the export of a toolchain.

To build them, download the archive from the official site of AUTOSAR:
<https://www.autosar.org/fileadmin/standards/R22-11/CP/AUTOSAR_MOD_AISpecification.zip>. **AUTOSAR's own terms of use
apply to the download and to what is made from it. Read them first.** Then give the path of the archive to this command,
in the root directory of the repository:

```sh
python -m tools.harness.source --build ~/Downloads/AUTOSAR_MOD_AISpecification.zip
```

The command downloads nothing. It accepts only the archive that the reference was made from, checks both files by their
SHA-256 and says what it wrote. It does not overwrite a file with other content.

| Works without the two files | Needs `Epb_ConfigI.arxml` |
| --- | --- |
| `xavet arxml read` and `xavet arxml validate` | `xavet arxml compare` and `xavet session compare` with the EPB reference: they refuse with `arxml-comparison-refused` |
| The workspace, the plan, the records of a session and a draft of the report. A session with a closed trial that needs a comparison cannot be closed without it | `python -m tools.harness.validate reference/epb` and the other commands of `tools.harness` that read the architecture: they stop and name the archive and the command above |
| The VS Code extension | |
| All tests that use neither file | The other tests: they are skipped and give the same reason |

## The licensed AUTOSAR schema

The official AUTOSAR schema is licensed content. **Never commit it to this repository.** Keep your copy outside, or in
`/reference/schemas/`, which git ignores. A test fails if a schema is added to git.

Download it from the official site of AUTOSAR:
<https://www.autosar.org/fileadmin/standards/R22-11/FO/AUTOSAR_MMOD_XMLSchema.zip>. **AUTOSAR's own terms of use apply to
the download. Read them first.** The check needs two files of the archive, `AUTOSAR_00051.xsd` and `xml.xsd`.

Only `xavet arxml validate` uses the schema. It also needs the package `xmlschema>=3.3,<5`, which the installation above
leaves out. With older versions every document is reported as `blocked`.

```sh
python -m pip install --editable '.[xsd]'
```

Without the schema or the package the check reports `blocked`, never a pass, and everything else works. The SHA-256 of
the two schema files and the settings are in
[section 9 of the user guide](docs/user-guide.md#9-the-licensed-autosar-schema).

## Documents

| Document | Content |
| --- | --- |
| [User guide](docs/user-guide.md) | How to conduct an assessment, with one complete example |
| [CLI reference](docs/assessor-workbench-cli.md) | Every command, its output, the files it writes, its rules |
| [VS Code extension](docs/assessor-workbench-extension.md) | Installation, views, commands, limits |
| [Protocol](docs/assessor-workbench-protocol.md) | The `xavet/1` protocol between `xavet-service` and a client |
| [Methodology](docs/assessment-methodology.md) | The method, the mandatory gates, how verdicts are derived |
| [Criteria catalog](docs/assessment-criteria-catalog.md) | What is assessed |
| [Report template](docs/assessment-report-template.md) | What a report contains |
| [Information request](docs/sut-developer-information-request.md) | The questions to the developer of the toolchain |
| [Vocabulary](docs/assessment-vocabulary.md), [criteria index](docs/assessment-criteria-index.md), [gates](docs/assessment-gates-v0.1.md), [applicability](docs/assessment-applicability-matrix.md), [finding mapping](docs/assessment-finding-mapping.md) | Views generated from `tools/assessment/catalog/` |
| [EPB reference](reference/epb/README.md), [its interfaces](docs/reference-epb-interfaces.md), [its provenance](reference/epb/PROVENANCE.md) | The trusted reference and where it comes from |

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) says how to report a defect or an idea, and
[what to know when you change the code](CONTRIBUTING.md#changing-the-code). [SECURITY.md](SECURITY.md) says how to
report a vulnerability.

The tests and the check of the reference also need a C compiler (`cc`, `clang` or `gcc`), and the tests need `nm`. Run
all tests in four processes, or one file:

```sh
python -m pytest tools/harness/tests tools/assessment/tests -n 4
python -m pytest tools/assessment/tests/test_report.py
```

Check the format, the lint rules and the types (the test suite does the same), and the reference itself.
`python -m ruff format .` repairs the format.

```sh
python -m ruff format --check .
python -m ruff check .
python -m mypy
python -m tools.harness.validate reference/epb
```

The last command and about one test in ten need the
[files that you build yourself](#two-files-that-you-build-yourself).

The VS Code extension needs Node 24 or newer. Its other tests are in its [README](clients/vscode/README.md).

```sh
npm --prefix clients/vscode ci
npm --prefix clients/vscode run typecheck
npm --prefix clients/vscode test
```

## Licence

Copyright 2026 Konstantin Tarandevich. Licensed under the [Apache License 2.0](LICENSE). The [NOTICE](NOTICE) file goes
with it.

The files `reference/epb/arch/Epb_ConfigI.arxml` and `tools/assessment/fixtures/arxml/epb/known-good-export.arxml` are
derived from material of AUTOSAR, which has its own terms of use. The private repository holds both files. The public
repository holds neither: you [build them](#two-files-that-you-build-yourself) from an archive that you download under
AUTOSAR's terms. In both cases read the [licensing note](reference/epb/PROVENANCE.md#licensing-note) before you use one
of them or a file made from it.

## About this copy

XAVET is developed in a private repository. The public repository is a copy that a script assembles from it, without the
history. If you read this in the public repository:

- Revision ids, for example in `reference/epb/PROVENANCE.md`, name commits of the private repository.
- Some files in `reference/epb/`, files generated from them, and a few other files in `tools/` and `clients/` name
  documents that are not published.
- In `reference/epb/PROVENANCE.md` five passages are replaced by shorter ones. Two give only the general reason why a
  component of the reference was renamed. Three say only that the reviewer is also the owner of this project. Nothing
  else is changed in any file.
- The [two files made from AUTOSAR material](#two-files-that-you-build-yourself) are left out. Documents that speak of
  them as committed describe the private repository. This is so in `reference/epb/PROVENANCE.md`, above all in its
  licensing note, which is a trust record and is not edited for this copy. The files that you build are the same, byte
  for byte.

In the private repository nothing is replaced or left out.
