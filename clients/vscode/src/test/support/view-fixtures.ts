/**
 * The `Result` builders and the fake service every view suite reads a view model out of.
 *
 * Four suites had written these by hand, and the copies had already stopped agreeing: three of the
 * four `FakeService`s had lost fields the first one carried (`started`, `advertised`, `failure`),
 * so a claim one suite could make was quietly unmakeable in the next. Hoisted here for the reason
 * `protocol-methods.ts` states about its own list -- more copies are more places to go stale --
 * and onto the *strongest* version rather than the most recent one.
 *
 * Nothing here imports `vscode`: the view tier is plain Mocha under plain Node, where a compiled
 * `require("vscode")` throws `MODULE_NOT_FOUND`.
 */

import { Issue, ServiceResultJson } from "../../activation/detect";
import { WorkspaceService } from "../../activation/workbench";
import { JsonObject } from "../../protocol/framing";
import { V1_READ_ONLY_METHODS } from "./protocol-methods";

/** One `Issue`, exactly as `Issue.to_json()` emits it: three keys, all strings, all present. */
export function issue(code: string, message = `${code} happened`, location = ""): Issue {
  return { code, message, location };
}

/** A service `Result` envelope, as the protocol delivers it. */
export function result(
  ok: boolean,
  data: unknown,
  issues: readonly Issue[] = [],
): ServiceResultJson {
  return { ok, data, issues };
}

/** A successful `Result`. `ok` is derived from `issues` on the service side, so it carries none. */
export function ok(data: unknown): ServiceResultJson {
  return result(true, data, []);
}

/**
 * A failed `Result`, which may still carry `data`.
 *
 * `workspace.validate` always does, and `plan.show` does or does not depending on how far
 * `_inspect_plan` got -- so `data` is a parameter rather than assumed `null`.
 */
export function failed(data: unknown, ...issues: Issue[]): ServiceResultJson {
  return result(false, data, issues);
}

/**
 * One workspace's service, recording what it was asked. No child process anywhere.
 *
 * `advertised` starts as the whole v1.0 read-only set, so a suite that cares about extensibility
 * rule 5 narrows it and every other suite ignores it; `failure` makes a service that cannot be
 * started, which is the `service-unavailable` row; `started` counts handshakes, which is how the
 * "one round trip per refresh" claims are made.
 */
export class FakeService implements WorkspaceService {
  readonly calls: string[] = [];
  started = 0;
  advertised: readonly string[] = [...V1_READ_ONLY_METHODS];
  answers = new Map<string, ServiceResultJson>();
  failure: Error | null = null;

  async start(): Promise<readonly string[]> {
    this.started += 1;
    if (this.failure !== null) {
      throw this.failure;
    }
    return this.advertised;
  }

  supports(method: string): boolean {
    return this.advertised.includes(method);
  }

  async call(method: string): Promise<JsonObject> {
    this.calls.push(method);
    return (this.answers.get(method) ?? ok(null)) as unknown as JsonObject;
  }

  async dispose(): Promise<void> {}
}

/** A workspace in exactly as much of `WorkspaceSession`'s shape as a view reads. */
export function workspace(
  root: string,
  service: FakeService,
): { root: string; service(): WorkspaceService } {
  return { root, service: () => service };
}
