/**
 * The one measured `plan.show` capture, and the builders that shape it.
 *
 * Task 8 measured this response against the reference workspace; Task 9's suite says in its own
 * header that it reuses that capture. It did not -- it held a second copy, and the two had already
 * diverged (`assessment_plan.scope_ref.per_layer_operations`, and a `coverage_gaps` entry the
 * second copy had flattened to `[]`), which is precisely the failure the header claimed was
 * impossible. There is one corpus now, and it is the measured one.
 *
 * **The seventh artifact is part of the fixture, not part of the service.** Six names ship today
 * (`plan_service.GENERATED_ARTIFACT_NAMES`); nothing in `planView.ts`, `artifactDocuments.ts` or
 * `render.ts` may know that number, so both suites need a witness for "a seventh appears the day
 * the service starts sending one". It is one name here rather than a different invented one per
 * suite.
 *
 * Nothing is recomputed: every `content_hash` below is the digest the capture carried.
 */

import { Issue, ServiceResultJson } from "../../activation/detect";
import { JsonObject } from "../../protocol/framing";
import { PLAN_SHOW_METHOD, PlanViewModel, planViewModel } from "../../views/planView";
import { issue } from "./view-fixtures";

/** The six names `plan_service.GENERATED_ARTIFACT_NAMES` states, in the order it states them. */
export const PLAN_ARTIFACT_NAMES: readonly string[] = [
  "assessment_plan",
  "reference_input_manifest",
  "reference_input_payload",
  "operator_test_sheet",
  "control_point_list",
  "evidence_request",
];

/** The witness for a generated artifact this client has never heard of. Never one the service has. */
export const SEVENTH_ARTIFACT_NAME = "future_generated_artifact";

/** Every name a fixture can build, the invented seventh included. */
export const PLAN_ARTIFACT_NAMES_WITH_SEVENTH: readonly string[] = [
  ...PLAN_ARTIFACT_NAMES,
  SEVENTH_ARTIFACT_NAME,
];

/** The digests the captured response carried, per artifact. Never recomputed here. */
export const PLAN_CONTENT_HASHES: Readonly<Record<string, string>> = {
  assessment_plan: "sha256:287c7d7d7c07c4d206b4f1398fc2afc9b4b1f448bd01686911d99069d15ed60c",
  reference_input_manifest:
    "sha256:bfffe8781b40856c9c61d109040aae7dbe1fa8df56b00533c38e1540a2cd02df",
  reference_input_payload:
    "sha256:cb3dfeeab84fc29d04661ae31772a81c8d6469c311d8e7869011371fea2dfa32",
  operator_test_sheet: "sha256:8028e787f0e5a8bd8484661299a36caa21e2b6e0bfd43628c8ce1fbfa62184bb",
  control_point_list: "sha256:80b210e2bd821ea6821446bf93498493144a31e85ad2f60e272f92e44f787bd4",
  evidence_request: "sha256:e9056280acdf7691270ba9119a2739343a77c7fd8ab5656f53460d44779c1612",
  [SEVENTH_ARTIFACT_NAME]:
    "sha256:0000000000000000000000000000000000000000000000000000000000000000",
};

/** The abridged `content` tree each captured artifact carried, keyed by name. */
export const PLAN_CONTENTS: Readonly<Record<string, JsonObject>> = {
  assessment_plan: {
    planning_basis: {
      layers_in_scope: ["architecture"],
      per_layer_operations: { architecture: ["edit", "generate", "validate"] },
    },
    scope_ref: {
      profile_id: "fixture-incomplete-profile",
      layers: ["architecture"],
      per_layer_operations: { architecture: ["edit", "generate", "validate"] },
    },
    reference_ref: { reference_id: "epb", version: "1.0.0" },
    coverage_gaps: [
      {
        kind: "unlinkable-variant",
        variant_ref: "mut_swapped_guard_priority_order",
        input_class: "mutation",
        detail:
          "variant 'mut_swapped_guard_priority_order' has empty related_facts and input_class " +
          "'mutation' != 'normal' -- it can never be linked to any claim's projected facts",
      },
    ],
  },
  reference_input_manifest: { reference_id: "epb", payload_entries: 3 },
  reference_input_payload: { reference_id: "epb", version: "1.0.0", entries: [] },
  operator_test_sheet: {
    assessment_plan_ref: { content_hash: PLAN_CONTENT_HASHES["assessment_plan"] as string },
    test_cases: [],
  },
  control_point_list: {
    assessment_plan_ref: { content_hash: PLAN_CONTENT_HASHES["assessment_plan"] as string },
    control_points: [
      {
        control_point: "input checkpoint recorded",
        scope: { layer: "architecture", operation: "validate" },
        test_case_id:
          "tc-architecture--validate--uc-incomplete--mut-flipped-expected-port-direction--" +
          "cli-validate--602328b941978eb1",
      },
    ],
  },
  evidence_request: {
    assessment_plan_ref: { content_hash: PLAN_CONTENT_HASHES["assessment_plan"] as string },
    evidence_requests: [],
  },
  [SEVENTH_ARTIFACT_NAME]: { invented_here: true, entries: [1, 2, 3] },
};

/** The `plan-not-built` issue, verbatim from `_inspect_plan` (`plan_service.py`). */
export function planNotBuilt(): Issue {
  return issue(
    "plan-not-built",
    "this workspace has no plan to review: it tracks no assessment_plan, " +
      "reference_input_manifest, reference_input_payload, operator_test_sheet, " +
      "control_point_list, evidence_request object(s). Run `xavet plan build` first.",
    "objects.assessment_plan",
  );
}

/** One entry of the `artifacts` mapping, in the key order the service builds it in. */
export function planArtifact(name: string, overrides: Record<string, unknown> = {}): JsonObject {
  const hash = PLAN_CONTENT_HASHES[name] as string;
  return {
    object: name,
    path: `generated/${name}-${hash.slice("sha256:".length)}.json`,
    content_hash: hash,
    content: PLAN_CONTENTS[name] as JsonObject,
    ...overrides,
  } as JsonObject;
}

/** The whole `artifacts` mapping over `names`, plus whatever `extra` a case wants beside them. */
export function planArtifacts(
  names: readonly string[] = PLAN_ARTIFACT_NAMES,
  extra: Record<string, unknown> = {},
): JsonObject {
  const mapping: Record<string, unknown> = {};
  for (const name of names) {
    mapping[name] = planArtifact(name);
  }
  return { ...mapping, ...extra } as JsonObject;
}

/** `plan.show`'s `data`, in the key order `get_plan_review_view` builds it in. */
export function planShowData(overrides: Record<string, unknown> = {}): JsonObject {
  return {
    status: "plan-generated",
    profile_id: "fixture-incomplete-profile",
    reference_id: "epb",
    artifacts: planArtifacts(),
    ...overrides,
  } as JsonObject;
}

/** One plan model from an already-captured response, which is the whole of this view's input. */
export function planModel(root: string, result: ServiceResultJson): PlanViewModel {
  return planViewModel({ root, show: { kind: "answered", method: PLAN_SHOW_METHOD, result } });
}
