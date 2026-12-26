/**
 * The two pieces of scaffolding both protocol suites need, in the place this package already keeps
 * shared test support (`package-tree.ts`, `module-specifiers.ts`).
 *
 * `Recorder` is a `FrameTransport` that keeps bytes, and `rejects` is a rejection assertion. Neither
 * is a *claim* -- `client.test.ts` and `acceptance.test.ts` state their own, and each still wires
 * its own client, with its own identity and its own collected faults, so the acceptance suite stays
 * independent evidence rather than a second call into one shared setup.
 */

import * as assert from "node:assert/strict";

import { FrameTransport } from "../../protocol/client";
import { JsonObject, readFrames } from "../../protocol/framing";

/**
 * A transport that keeps every byte the client handed it.
 *
 * Frames are decoded with the client's own reader rather than with `JSON.parse`: an expectation
 * derived from V8's parser is an assertion about V8. `bytes` keeps the raw buffers, which is what
 * the fixture comparisons need.
 */
export class Recorder implements FrameTransport {
  readonly bytes: Buffer[] = [];
  /** When set, `send` throws it -- a stream that refused the write. */
  failure: Error | null = null;

  send(frame: Uint8Array): void {
    if (this.failure !== null) {
      throw this.failure;
    }
    this.bytes.push(Buffer.from(frame));
  }

  /** Every frame sent so far, decoded. */
  get frames(): JsonObject[] {
    return readFrames(this.bytes).map((outcome) => {
      assert.equal(
        outcome.error,
        null,
        `the client emitted bytes that are not a frame: ${outcome.error?.message}`,
      );
      return outcome.payload as JsonObject;
    });
  }

  /** The one frame sent so far, decoded; fails if there is not exactly one. */
  only(): JsonObject {
    const frames = this.frames;
    assert.equal(frames.length, 1, `expected exactly one frame, got ${frames.length}`);
    return frames[0] as JsonObject;
  }
}

/** Assert a promise rejects with `type`, and hand the error back for further inspection. */
export async function rejects<T extends Error>(
  promise: Promise<unknown>,
  type: new (...args: never[]) => T,
): Promise<T> {
  try {
    await promise;
  } catch (cause: unknown) {
    if (!(cause instanceof type)) {
      throw new Error(`expected ${type.name}, got ${String(cause)}`);
    }
    return cause;
  }
  throw new Error(`expected a rejection with ${type.name}, but the promise resolved`);
}
