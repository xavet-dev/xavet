"""The issue codes of the `xavet arxml` group, and the literal its refusals fall back to.

A module of their own because `read` and `compare` share one code and the literal, and importing
either from `arxml_commands`, which registers both verbs, would be a cycle. `arxml_commands`
re-exports the codes.
"""

from __future__ import annotations

#: A document was checked and found not to conform to the schema the operator declared.
ISSUE_DOCUMENT_INVALID = "arxml-schema-invalid"

#: A document could not be checked at all -- no schema, no validator, an unresolvable import closure
#: or bytes the hardened loader refused. One code for all four, because the consequence is the same:
#: nothing may be concluded from the absence of a verdict. The *reason* is in the message.
ISSUE_VALIDATION_BLOCKED = "arxml-validation-blocked"

#: The run produced an outcome but no record could be built or written from it -- a document outside
#: the directory its key would be relative to, or an output path that cannot be written.
ISSUE_RECORD_UNWRITABLE = "arxml-record-unwritable"

#: `read` was pointed at bytes the hardened loader, or the candidate reader's own root-namespace
#: check, refused. Its own code rather than :data:`ISSUE_VALIDATION_BLOCKED`, because nothing was
#: blocked: no schema, no validator and no configuration is involved in a read, and the only thing
#: that can go wrong is the document itself. The message names the refusal's own reason.
ISSUE_DOCUMENT_UNREADABLE = "arxml-document-unreadable"

#: `compare` was pointed at inputs whose provenance cannot be established: no schema-validation
#: record, a record that is not one, a record naming no such document, one filing it with no digest,
#: or one whose digest is other bytes. One code for all five, exactly as
#: :data:`ISSUE_VALIDATION_BLOCKED` is one code for four blocked reasons -- the consequence is the
#: same, and it is that a comparison performed anyway would produce an artifact that looks like an
#: assessment of this document and is not. The *reason* is in the message.
ISSUE_COMPARISON_UNVERIFIED_CANDIDATE = "arxml-comparison-unverified-candidate"

#: `compare` refused for any other named reason: an input that could not be read, or that is not the
#: document it claims to be -- the contract, its fact manifest, its join configuration, the identity
#: map or the per-test policy. Its own code rather than the one above, because that one is a
#: statement about the *candidate's provenance* and this one is a statement about the inputs a
#: comparison is made with; an operator resolves them in two different places.
ISSUE_COMPARISON_REFUSED = "arxml-comparison-refused"

#: One per finding a comparison produced. A finding is not a refusal and not a verdict: the run
#: happened, the result is in the payload, and this is how the operator running the verb sees what it
#: found without reading the JSON. It is also what makes a comparison that found something exit 1 --
#: `validate` emits one issue per document that was not `valid` for the same reason.
ISSUE_COMPARISON_FINDING = "arxml-comparison-finding"

#: Where a refusal points when the path the operator gave has no basename at all -- `--file .`, or a
#: path ending in a separator. The operator's own path is not an option: console output travels, and
#: the directory a document was read from names the machine it was read on. A literal is the honest
#: answer, and an empty `location` -- an issue pointing at nothing -- is the one thing it may not be.
UNNAMED_DOCUMENT = "(the path given)"
