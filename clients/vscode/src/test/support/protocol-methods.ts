/**
 * The `xavet/1` method names, in one place per language (M2Db-2, Task 5).
 *
 * Both lists were module-local `const`s in `src/test/unit/acceptance.test.ts` -- which exports
 * nothing at all -- and M2Db-2 needs them in three more suites: the command table's "no contributed
 * command maps to a mutating method" guard (Task 5), the workspace view's "this provider reaches no
 * mutating method" guard (Task 6), and the M2Db acceptance suite's M2Dc-exclusion check (Task 11).
 * Three more copies of a seven-name list is three more places for it to go stale, so this is a
 * **move**: `acceptance.test.ts` keeps using the same two names, imported from here.
 *
 * The Python twins stay where they are, and there are two of them:
 * `test_m2db1_acceptance.py` and M2Db-2's own `test_m2db_acceptance.py`, each restating the list
 * rather than importing it. That is not the same drift this module exists to stop -- an
 * *acceptance* suite that imported its expectation would be evidence only that a constant equals
 * itself, and both of those say so in their own docstrings. What must not happen is a client
 * reading a server's copy, or a server reading a client's: then the two implementations would be
 * judged against one list instead of against the protocol. This module is the one home on the
 * client side; `unit/m2dbAcceptance.test.ts` states the same rule from the other end.
 */

/**
 * The five read-only methods of protocol v1.0 -- everything M2Db ships.
 *
 * `plan.show` is the read-only plan view; `plan.review` is *not* a method and never was, which is
 * why it appears in neither list.
 */
export const V1_READ_ONLY_METHODS: readonly string[] = Object.freeze([
  "workspace.show",
  "workspace.validate",
  "intake.show",
  "scope.show",
  "plan.show",
]);

/**
 * The seven mutating methods M2Dc adds additively under `xavet/1`.
 *
 * None of them exists in v1.0. They are written down here so that "this plan reaches no mutating
 * method" is a claim with something to check against, rather than a promise about names nobody
 * enumerated -- "read-only" has to mean *unreachable*, not merely unused.
 */
export const M2DC_MUTATING_METHODS: readonly string[] = Object.freeze([
  "workspace.init",
  "workspace.repair",
  "intake.import-profile",
  "intake.import-reference",
  "plan.build",
  "plan.review.confirm",
  "plan.freeze",
]);
