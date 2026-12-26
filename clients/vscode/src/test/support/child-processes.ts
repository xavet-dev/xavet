/**
 * Whether a child process is still there, and waiting for what happens in its own time.
 */

import * as assert from "node:assert/strict";

/** Whether a process is still in this machine's process table. */
export function alive(pid: number): boolean {
  try {
    // Signal 0 delivers nothing and only checks that the process exists and is reachable.
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

/** Wait until `condition` holds, or fail with `message`. */
export async function waitUntil(
  condition: () => boolean,
  message: string,
  timeoutMs = 15_000,
): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!condition()) {
    if (Date.now() >= deadline) {
      assert.fail(message);
    }
    await new Promise((resolve) => setTimeout(resolve, 20));
  }
}

/** Wait until `pid` is gone, or fail saying it is not. */
export async function waitUntilGone(pid: number): Promise<void> {
  await waitUntil(
    () => !alive(pid),
    `the service process ${String(pid)} outlived the window that owned it`,
  );
}

/**
 * Give something that must *not* happen the time to happen.
 *
 * Starting a process is asynchronous, so "nothing was started", asked at once, is true whatever was
 * started.
 */
export async function settle(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 200));
}
