/**
 * A `Notifier` that keeps what it was told, in one shape.
 *
 * Four suites had grown their own: two named `recorder()` with *incompatible* `Notice` types (an
 * object in one, a `[level, message]` tuple in the other), and two more that wrote the object shape
 * inline inside a harness. One concept in four spellings means a case moved between suites has to
 * be rewritten to say the same thing, so this is the one spelling -- the object, because a tuple
 * makes `notices.some(([level, message]) => ...)` read as positions rather than as names.
 */

import { NoticeLevel, Notifier } from "../../service/process";

/** One thing the extension said, and how loudly. */
export interface Notice {
  readonly level: NoticeLevel;
  readonly message: string;
}

/** A recording {@link Notifier} plus the list it writes into, in arrival order. */
export function recorder(): { notify: Notifier; notices: Notice[] } {
  const notices: Notice[] = [];
  return {
    notify: (level: NoticeLevel, message: string): void => {
      notices.push({ level, message });
    },
    notices,
  };
}
