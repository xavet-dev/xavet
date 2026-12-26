/**
 * Which notices interrupt the assessor, and how many of them.
 *
 * The extension's "and says so plainly" is a real obligation: a Workbench that shows nothing while
 * the reason sits in a panel nobody opened is the failure this milestone is written against. But
 * `service/process.ts` routes every uncorrelated response, every discarded frame and every stdin
 * `EPIPE` through a warning, so an unbounded popup policy makes a service writing garbage to stdout
 * produce one modal toast per bad frame -- and the editor unusable while the real explanation
 * scrolls past.
 *
 * The policy lives in `service/notices.ts` rather than inside `extension.ts`'s closure precisely so
 * these cases can exist: the popup half was previously unreachable from any test.
 */

import * as assert from "node:assert/strict";

import { POPUP_BUDGET, POPUP_BUDGET_MESSAGE, noticeRouter } from "../../service/notices";
import { NoticeLevel } from "../../service/process";

/** Both sinks, recording. `extension.ts` builds the same pair from the output channel and window. */
function sinks() {
  const logged: Array<{ level: NoticeLevel; message: string }> = [];
  const popped: Array<{ level: string; message: string }> = [];
  return {
    logged,
    popped,
    notify: noticeRouter({
      log: (level, message) => void logged.push({ level, message }),
      popUp: (level, message) => void popped.push({ level, message }),
    }),
  };
}

describe("routing a notice", () => {
  it("writes everything to the channel, whatever its level", () => {
    const sink = sinks();

    sink.notify("info", "one");
    sink.notify("warning", "two");
    sink.notify("error", "three");

    assert.deepEqual(sink.logged, [
      { level: "info", message: "one" },
      { level: "warning", message: "two" },
      { level: "error", message: "three" },
    ]);
  });

  it("interrupts for a warning and an error, and never for an informational line", () => {
    // The service child's stderr arrives as `info`, line by line. A popup per log line would be
    // the same failure the budget below exists for, only louder.
    const sink = sinks();

    sink.notify("info", "INFO xavet.service starting");
    sink.notify("warning", "a workspace tried to set xavet.servicePath");
    sink.notify("error", "the XAVET service exited unexpectedly");

    assert.deepEqual(sink.popped, [
      { level: "warning", message: "a workspace tried to set xavet.servicePath" },
      { level: "error", message: "the XAVET service exited unexpectedly" },
    ]);
  });

  it("says the same sentence once, however often it is reported", () => {
    const sink = sinks();

    for (let index = 0; index < 20; index += 1) {
      sink.notify("warning", "a frame was discarded");
    }

    assert.deepEqual(sink.popped, [{ level: "warning", message: "a frame was discarded" }]);
    assert.equal(sink.logged.length, 20, "the channel dropped a line it was given");
  });

  it("stops interrupting after the budget, and says so before it does", () => {
    // A service writing garbage to stdout produces one fault per bad frame, each with its own
    // sentence, so deduplication alone does not bound them.
    const sink = sinks();

    for (let index = 0; index < POPUP_BUDGET + 10; index += 1) {
      sink.notify("warning", `fault number ${String(index)}`);
    }

    assert.equal(sink.popped.length, POPUP_BUDGET);
    assert.match(String(sink.popped[POPUP_BUDGET - 1]?.message), /fault number 4/);
    assert.ok(
      String(sink.popped[POPUP_BUDGET - 1]?.message).includes(POPUP_BUDGET_MESSAGE),
      "the last popup did not say where the rest would go",
    );
    assert.equal(sink.logged.length, POPUP_BUDGET + 10, "the channel dropped a line it was given");
  });

  it("stops remembering sentences once nothing can pop again", () => {
    // The deduplication set is what makes "the same sentence pops once" true, and past the budget
    // it can no longer change any outcome. `process.ts` routes every discarded frame and every
    // uncorrelated response through a warning whose text carries the frame, so a service writing
    // garbage to stdout used to grow this set for as long as the window lived -- unbounded memory
    // in the one process the assessor cannot restart without losing their editor state.
    const sink = sinks();

    for (let index = 0; index < POPUP_BUDGET + 5000; index += 1) {
      sink.notify("warning", `fault number ${String(index)}`);
    }

    assert.ok(
      sink.notify.remembered <= POPUP_BUDGET,
      `the router is holding ${String(sink.notify.remembered)} sentences it can never use again`,
    );
    assert.equal(sink.popped.length, POPUP_BUDGET, "the budget itself changed");
    assert.equal(sink.logged.length, POPUP_BUDGET + 5000, "the channel dropped a line it was given");
  });

  it("keeps the budget per router, so one window's noise is not another's", () => {
    const noisy = sinks();
    const quiet = sinks();

    for (let index = 0; index < POPUP_BUDGET + 5; index += 1) {
      noisy.notify("error", `fault ${String(index)}`);
    }
    quiet.notify("error", "the only thing this window had to say");

    assert.equal(noisy.popped.length, POPUP_BUDGET);
    assert.equal(quiet.popped.length, 1);
    assert.equal(quiet.popped[0]?.message, "the only thing this window had to say");
  });
});
