"""Assessor workbench application services over the deterministic M1/M2 assessment core.

This package (M2Da) adds the *stateful* half of the assessor workbench: a versioned,
file-system-backed workspace, a content-addressed and integrity-verified object store, an
operation-tagged and recoverable commit protocol with an append-only audit trail, workspace locking,
and the application-service functions (intake, scope, plan/review/freeze) a CLI -- and later the VS
Code extension's stdio protocol (M2Db) -- drive.

It adds **no assessment logic**. Every normative computation (applicability, scope resolution,
reference selection, planning, package building, the renderer projections) is called on
`tools.assessment`'s existing frozen M1/M2 modules, never re-derived here.

Like the rest of `tools.assessment`, this package is **reference-neutral**: it never imports
`tools.harness`, never hard-codes a reference id (EPB or otherwise), and never assumes a
reference-specific directory layout. Reference material enters only as already-loaded plain
dicts/bytes handed in by the caller.
"""
