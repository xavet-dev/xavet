/**
 * The one Workbench a window holds, and the rule that it is never two (M2Db-2, Task 4).
 *
 * A folder added to or removed from an already multi-root window does not restart the extension
 * host, so the extension rebuilds its `Workbench` over the new folder set. That rebuild is not
 * instantaneous: tearing the old one down waits out every service child's shutdown grace period,
 * seconds at a time for a child that is not reading its stdin. `onDidChangeWorkspaceFolders` can
 * fire again inside that window -- adding two folders through the picker is two events -- and an
 * unserialized rebuild then has two calls in flight, each of which sees no current Workbench,
 * disposes nothing, builds one and starts it:
 *
 * * two sets of `TreeDataProvider`s, one `TextDocumentContentProvider` and one `EventEmitter` too
 *   many, registered against the same four view ids and reachable by nobody;
 * * the orphan's service processes owned by an object no `dispose()` will ever reach again;
 * * two "reopened" notices and two context-key announcements for one folder change.
 *
 * So this module owns the sequencing, and nothing else does: every rebuild is chained onto the
 * previous one, and `extension.ts` holds the result rather than a bare `let workbench`. It also
 * owns the two things the bare version got wrong even when it did not race -- a rebuild whose
 * teardown throws must still leave the window with a usable Workbench, and the disposal registered
 * with the extension context must be **one** entry rather than one more per folder change.
 *
 * Pure, over the same injected ports as everything else here: no `vscode`, and no knowledge of what
 * a Workbench *is* beyond starting and disposing one.
 */

import { Notifier, messageOf } from "../service/process";

/** As much of a `Workbench` as this holder needs; `activation/workbench.ts` has all of it. */
export interface RestartableWorkbench {
  /** Run the gate and register whatever the window shows. Synchronous, as `Workbench.start()` is. */
  start(): unknown;
  /** Stop everything this Workbench owns, including every service child. */
  dispose(): Promise<void>;
}

/** What the holder needs from its window. */
export interface WindowPorts<W extends RestartableWorkbench> {
  /** Build a Workbench over the folders the window holds **now**, not the ones it held before. */
  build(): W;
  /** Where a teardown or a rebuild that failed is reported. */
  readonly notify: Notifier;
}

/** Said once per folder change, when the window's views come back. */
export const REOPENED_MESSAGE =
  "The XAVET Assessor Workbench reopened for this window's workspace folders.";

/**
 * The window's Workbench, rebuilt one at a time.
 *
 * Everything that mutates the held Workbench goes through the same promise chain, so "this window
 * has at most one Workbench, and the one it has is the one `current` names" is a property of the
 * type rather than of the order the editor happened to deliver events in.
 */
export class WindowWorkbench<W extends RestartableWorkbench> {
  private readonly ports: WindowPorts<W>;
  private held: W | null = null;
  /**
   * The tail of the rebuild chain, which can never be a rejected promise.
   *
   * Every body already catches its own faults, but the *reporting* is not itself infallible: the
   * `Notifier` bottoms out in an output channel, and the channel is disposed before the entry that
   * disposes this holder. A throw from there would leave this field rejected, and a rejected tail
   * skips every later `.then(onFulfilled)` in the chain -- including the one `dispose()` adds. The
   * window would silently stop rebuilding and stop tearing its services down, which is the failure
   * this chain exists to prevent. So the tail is the *caught* promise and the caller gets the real
   * one.
   */
  private queue: Promise<void> = Promise.resolve();
  private closed = false;

  constructor(ports: WindowPorts<W>) {
    this.ports = ports;
  }

  /** The Workbench this window holds, or `null` before {@link open} and after {@link dispose}. */
  get current(): W | null {
    return this.held;
  }

  /**
   * Build and start the first Workbench.
   *
   * Called once, at activation, before any event source that could queue a rebuild is subscribed;
   * synchronous for the same reason `activate()` is, so the window's state is settled by the time
   * the editor has the extension's exports.
   */
  open(): void {
    // Guarded exactly as `reopen()` is, and for a sharper reason: this is the path *every*
    // activation takes. `start()` resolves the service executable -- but only for a window that
    // passed the trust gate and holds a usable folder -- and registers four tree providers, a
    // content provider and two emitters; a throw out of either used to propagate out of
    // `activate()` -- VS Code marks the extension failed, nothing reaches the output channel, and
    // the exports the Extension Host suite reads are never returned. Held before it is started, so
    // a `start()` that threw still leaves the window something to dispose.
    try {
      const opened = this.ports.build();
      this.held = opened;
      opened.start();
    } catch (cause: unknown) {
      this.report(
        "error",
        `the XAVET Assessor Workbench could not open for this window's workspace folders: ` +
          `${messageOf(cause)}`,
      );
    }
  }

  /**
   * Replace the Workbench with one built over the folders the window now holds.
   *
   * The old one is disposed first, which stops every service process it owned and closes the pool
   * that owned them for good; the replacement resolves the executable again -- when it turns out to
   * be a window that could use one -- and gets a new pool, so a folder that is still open pays for
   * one new process the next time a view asks: the price of never leaving one behind for a folder
   * that is gone.
   *
   * Chained rather than concurrent: a second folder change arriving while the first teardown is
   * still waiting out a child's shutdown grace waits for it, instead of building a second window's
   * worth of registrations beside it.
   */
  rebuild(): Promise<void> {
    const next = this.queue.then(async () => this.reopen());
    this.queue = next.catch(() => undefined);
    return next;
  }

  /**
   * Dispose whatever this window holds, and refuse to build anything after it.
   *
   * Chained onto the same queue as a rebuild, so a folder change that arrived a moment before the
   * window closed cannot resurrect a Workbench behind the teardown.
   */
  dispose(): Promise<void> {
    this.closed = true;
    const next = this.queue.then(async () => {
      const active = this.held;
      this.held = null;
      try {
        await active?.dispose();
      } catch (cause: unknown) {
        this.report(
          "error",
          `the XAVET Assessor Workbench could not be stopped cleanly: ${messageOf(cause)}`,
        );
      }
    });
    this.queue = next.catch(() => undefined);
    return next;
  }

  /** One rebuild, whose faults are reported rather than thrown at whatever fired the event. */
  private async reopen(): Promise<void> {
    if (this.closed) {
      return;
    }
    const previous = this.held;
    this.held = null;
    try {
      await previous?.dispose();
    } catch (cause: unknown) {
      // Reported, and then the rebuild continues: a teardown that failed is a reason to say so,
      // not a reason to leave the window with no Workbench and every command answering "not
      // active" until it is reloaded.
      this.report(
        "error",
        `the previous XAVET Assessor Workbench could not be stopped cleanly: ${messageOf(cause)}`,
      );
    }
    // Re-checked after the await: `dispose()` may have been called while the teardown ran, and a
    // window that is closing must not be handed a new Workbench nobody will ever dispose.
    if (this.closed) {
      return;
    }
    try {
      const next = this.ports.build();
      // Held before it is started, so a `start()` that throws still leaves the window with
      // something to report and something to dispose.
      this.held = next;
      this.report("info", REOPENED_MESSAGE);
      next.start();
    } catch (cause: unknown) {
      this.report(
        "error",
        `the XAVET Assessor Workbench could not reopen for this window's workspace folders: ` +
          `${messageOf(cause)}`,
      );
    }
  }

  /**
   * Say something, and never fail at it.
   *
   * The `Notifier` is an output channel in the shipping window, and `context.subscriptions` disposes
   * that channel *before* the entry that disposes this holder -- so the teardown this class exists
   * to guarantee runs at exactly the moment writing to the channel throws. A holder whose reporting
   * can take its own chain down reports nothing and disposes nothing; losing one sentence is the
   * smaller failure, so it is the one this makes.
   */
  private report(level: "info" | "error", message: string): void {
    try {
      this.ports.notify(level, message);
    } catch {
      // Nowhere left to say it: the sink that would have carried this sentence is what failed.
    }
  }
}
