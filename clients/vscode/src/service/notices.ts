/**
 * Which notices deserve a popup, and how many of them (M2Db-2, Task 4).
 *
 * Everything the extension has to say goes to the output channel -- the service child's stderr line
 * by line included, because a log with holes in it is worse than no log. A warning or an error
 * *additionally* surfaces once as a notification, because "the Workbench is doing nothing and the
 * reason is in a panel you have not opened" is the failure mode this milestone's "and says so
 * plainly" is written against.
 *
 * Unbounded, that second half is its own failure. `service/process.ts` routes every uncorrelated
 * response, every framing discard and every stdin `EPIPE` through a warning, so a service writing
 * garbage to stdout produces one notification per bad frame and the editor becomes unusable while
 * the actual explanation scrolls past. Two rules fix it without hiding anything:
 *
 * * **the same sentence pops once.** A repeated message is a repeated symptom, not new information;
 * * **a window pops at most {@link POPUP_BUDGET} times.** Past that the channel is the place, and
 *   the last popup says so rather than leaving the user wondering why the toasts stopped.
 *
 * The channel keeps *everything*, always: this decides only what interrupts.
 *
 * Pure over an injected sink pair, so the policy is unit-testable -- which the popup half of
 * `extension.ts` was not.
 */

import { NoticeLevel, Notifier } from "./process";

/** How many notifications one window may raise before the output channel becomes the only place. */
export const POPUP_BUDGET = 5;

/** What is said once, in place of the popups that are no longer raised. */
export const POPUP_BUDGET_MESSAGE =
  "Further XAVET Assessor Workbench warnings and errors will be written only to the " +
  "XAVET Assessor Workbench output channel (View > Output).";

/** Where the two halves of a notice go. `extension.ts` builds both from the real editor API. */
export interface NoticeSinks {
  /** Every notice, verbatim, whatever its level. The output channel. */
  log(level: NoticeLevel, message: string): void;
  /** A notice that also interrupts. `showWarningMessage` / `showErrorMessage`. */
  popUp(level: "warning" | "error", message: string): void;
}

/**
 * A `Notifier` that also says how much it is still remembering.
 *
 * The count exists because the bound below is otherwise invisible: the router's *behaviour* past
 * the budget is identical whether it remembers five sentences or five million, so nothing else
 * could tell a leak from a fixed one. It is an observation and can start nothing, like the pool's
 * `pids`.
 */
export interface NoticeRouter extends Notifier {
  /** How many distinct sentences this router still holds, to deduplicate popups against. */
  readonly remembered: number;
}

/**
 * A `Notifier` that logs everything and interrupts sparingly.
 *
 * Stateful by construction -- the budget is per window -- so one of these is built per activation
 * and handed to everything that reports.
 */
export function noticeRouter(sinks: NoticeSinks): NoticeRouter {
  const seen = new Set<string>();
  let raised = 0;
  const route = (level: NoticeLevel, message: string): void => {
    sinks.log(level, message);
    if (level !== "warning" && level !== "error") {
      return;
    }
    // Before the deduplication set is touched, not after. Past the budget nothing pops, so a
    // remembered sentence can never change an outcome -- and `process.ts` routes every discarded
    // frame and every uncorrelated response through a warning whose text carries the frame, so a
    // service writing garbage to stdout would otherwise grow this set without limit for as long as
    // the window lives.
    if (raised >= POPUP_BUDGET) {
      return;
    }
    if (seen.has(message)) {
      return;
    }
    seen.add(message);
    raised += 1;
    if (raised === POPUP_BUDGET) {
      // The last one carries the explanation, so the silence that follows is a stated decision
      // rather than something the user has to notice and wonder about.
      sinks.popUp(level, `${message}\n\n${POPUP_BUDGET_MESSAGE}`);
      return;
    }
    sinks.popUp(level, message);
  };
  // `defineProperty` rather than `Object.assign`: assign copies a getter's *value* once, and this
  // one has to answer for the set as it is now.
  return Object.defineProperty(route, "remembered", {
    get: (): number => seen.size,
    enumerable: true,
  }) as NoticeRouter;
}
