# XAVET Finding Mapping

**Catalog:** `finding-mapping` v0.1.0

<!-- GENERATED -- do not hand-edit. Regenerate via `tools/assessment/catalog/render.py`. -->

Normative machine-readable source: `tools/assessment/catalog/finding-mapping.yaml`. For every `architecture_finding_kind` of the vocabulary, the criteria and gates a finding of that kind bears on. A row is the widest reach of its kind: a finding is attributed only to those of the row's ids that the bound test case also lists.

A kind with no gate reaches none: G0-G5 are determined by observed facts an operator records, not by comparison findings.

| Finding kind | Criteria | Gates | Rationale |
|---|---|---|---|
| `missing-required-entity` | `D1.2`, `D1.4` | none | The exported architecture lacks an entity the contract selected. |
| `unexpected-entity` | `D1.2`, `D1.4` | none | The exported architecture holds an entity no selected fact accounts for. |
| `field-mismatch` | `D1.2`, `D1.4` | none | A port, interface, connector, data type or other record differs from the one the contract selected. |
| `unmapped-reference-target` | `D1.2`, `D1.4` | none | A reference whose target the identity map covers on one side only, so it resolves to no comparable identity. |
| `dangling-reference` | `D1.2`, `D1.4` | none | An unresolved reference inside the exported document. |
| `ambiguous-reference` | `D1.2`, `D1.4` | none | A reference to a key the exported document declares more than once. |
| `duplicate-declaration` | `D1.2`, `D1.4` | none | A namespace violation; the exported document declares one key more than once. |
| `identity-collision` | `D1.2`, `D1.4` | none | An identity violation; a duplicated key puts a selected fact out of reach. |
| `unmapped-canonical-id` | `D1.2` | none | An assessability finding about the identity map, not the artifact; it caps the criterion and never condemns it. |
| `candidate-repair` | `D1.2` | none | The exported document could not be read as it was written. |
| `validation-not-clean` | `D1.2` | none | Schema conformance is part of D1.2; an invalid document fails it, a blocked validation lowers the evidence strength. |
