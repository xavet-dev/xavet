"""Frozen, versioned, machine-readable catalogs for the XAVET assessment engine.

Each catalog file (`vocabulary.yaml`, `criteria.yaml`,
`applicability-rules.yaml`, `gates.yaml`) carries a top-level
`catalog: {id, version}` header and is the normative machine-readable
source for the concepts it covers. The prose documents under `docs/`
remain the authoritative statement of rationale and intent; `render.py`
produces generated Markdown *views* of these catalogs, never the reverse.
"""
