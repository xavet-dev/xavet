"""SUT-neutral assessment engine primitives for XAVET.

This package holds the schema/engine primitives that are shared across every
System Under Test (SUT) and every reference project: the vocabulary and
criteria catalogs, the SUT Profile schema, applicability rules, gate
definitions, and the record schemas (participant, evidence reference, test
case, operator checkpoint, gate observation, finding).

`tools.assessment` never encodes EPB-specific (or any other
reference-specific) knowledge -- that stays in `tools.harness`.
"""
