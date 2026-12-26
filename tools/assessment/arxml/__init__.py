"""XAVET's ARXML validator and candidate reader.

Two halves, and the split between them is the point. **The validator**
(M3B-1a) answers exactly one question -- *is this ARXML well formed against the official AUTOSAR
schema the operator named?* -- and deliberately answers no other: schema validity is a property of
the bytes, and establishing it needs no reader. **The reader** (M3B-1b) answers what the document
*says*, in a shape a comparison can consume, and concludes nothing about whether it is right.

Neither stands in for the other, and neither judges. A document no schema blessed still reads --
both EPB reference files are invalid against R22-11 and both read cleanly -- and a schema-valid
document may still say something wrong. The reader is emphatically **not** a second, weaker
validator: where a document writes no `SHORT-NAME` where one belongs -- or writes one where none
does, which shifts every key beneath it the same way -- detecting it is `validate`'s
job, which is why for an untrusted candidate a `read` is composed with a `validate` rather than
trusted alone. Comparing a graph against anything at all is M3B-2's, and lives nowhere here.

Five things are worth knowing before reading anything else here:

* **The schema never enters this repository.** It is licensed content. The operator supplies a
  directory through trusted configuration -- an explicit argument or a `XAVET_ARXML_SCHEMA_*`
  environment variable -- and what is recorded is the *digest* of every file in the resolved import
  closure, never a byte of it. This is the same trade `reference/epb/PROVENANCE.md` already makes for
  the upstream release package: the licensed bytes stay out, the digest goes in.
* **`blocked` is a first-class answer, not a skipped test.** A missing schema, a missing validator and
  an unresolvable import closure all mean the same thing to an assessor -- this check could not be
  performed, so nothing may be concluded from its absence. The validator itself arrives as the `xsd`
  optional extra rather than a core dependency, so the default install and CI have neither schema nor
  validator and exercise the `blocked` path on every run.
* **A validator's own message may never reach a finding.** Validators report violations by quoting
  the schema, and findings travel into reports and evidence bundles. Everything this package returns
  is stated in XAVET's own closed vocabulary, and the raw message is dropped at the boundary rather
  than stored and filtered later.
* **The input is untrusted.** `xavet arxml validate` can be pointed at a file from the party being
  assessed, so byte, depth, element, entity and external-reference limits belong here rather than in
  whatever reads a document next -- see `loading.py`, which refuses named and refuses whole. The
  reader reaches the same file through the same loader (`entities.load_candidate_document`) rather
  than parsing on its own, so there is no second parser in this package to be hardened separately.
* **What the reader cannot spell, it repairs and reports -- never refuses, and never emits
  unchanged.** A `SHORT-NAME` carrying a `/`, a `*-REF` with an empty segment, a namespace URI
  carrying the tag separator: each is escaped into an unambiguous key, the document's own spelling
  is kept in the record, and every departure is listed in the graph's `defects`, which is the one
  piece of the reader's bookkeeping that survives into the semantic projection -- because a
  comparison is what reports such a defect, and comparisons are made on projections.

This module is an intentionally empty package marker. The package's surface is the seven modules
below it -- `loading`, `schema_source`, `schema_validation` and `record` for the validator,
`entities`, `canonical` and `candidate` for the reader; re-exporting names here would create a
second way to spell each of them.
"""
