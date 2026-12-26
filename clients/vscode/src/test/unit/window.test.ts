/**
 * The one Workbench a window holds, across folder changes (M2Db-2, review fix).
 *
 * VS Code does not restart the extension host when a folder is added to or removed from an already
 * multi-root window, so the extension rebuilds its `Workbench` -- and that rebuild is *slow*: it
 * waits out every service child's shutdown grace period, seconds at a time for a child that is not
 * reading its stdin. `onDidChangeWorkspaceFolders` fires again inside that window whenever somebody
 * adds two folders, and the rebuild it fires had no serialization at all: both calls saw no current
 * Workbench, disposed nothing, and built and started one each. What that leaves behind is not a
 * cosmetic duplicate -- it is a second set of `TreeDataProvider` registrations against the same
 * four view ids, a second `TextDocumentContentProvider`, and a set of service child processes owned
 * by an object nothing can reach to dispose.
 *
 * None of that needs a running editor to observe, which is the point of the module under test: the
 * sequencing lives in `activation/window.ts` rather than in `extension.ts`'s closure, where no test
 * could reach it.
 */

import * as assert from "node:assert/strict";

import { REOPENED_MESSAGE, WindowWorkbench } from "../../activation/window";
import { recorder } from "../support/notice-recorder";

/**
 * A Workbench whose teardown the test releases by hand.
 *
 * The whole failure mode lives in the window between "the old one is being disposed" and "the new
 * one exists", so a fake that finishes disposing immediately could not express it.
 */
class FakeWorkbench {
  starts = 0;
  disposals = 0;
  disposed = false;
  /** Resolved by {@link finishDisposal}; `null` until `dispose()` is called. */
  private release: (() => void) | null = null;
  private disposal: Promise<void> | null = null;
  /** Whether the test has already said this teardown may finish, in whichever order it said it. */
  private released = false;

  /** What `start()` throws, for the case about a rebuild that could not come up. */
  startFails: Error | null = null;
  /** What `dispose()` rejects with, for the case about a teardown that failed. */
  disposeFails: Error | null = null;

  constructor(readonly index: number) {}

  start(): void {
    this.starts += 1;
    if (this.startFails !== null) {
      throw this.startFails;
    }
  }

  dispose(): Promise<void> {
    this.disposals += 1;
    this.disposal ??= new Promise<void>((resolve, reject) => {
      this.release = (): void => {
        this.disposed = true;
        if (this.disposeFails !== null) {
          reject(this.disposeFails);
          return;
        }
        resolve();
      };
      // A test may release a teardown before the holder gets around to starting it; the order the
      // two happen in is exactly what these cases are about, so the fake must not care.
      if (this.released) {
        this.release();
      }
    });
    return this.disposal;
  }

  /** Let the teardown finish, the way a child that finally exited would. */
  finishDisposal(): void {
    this.released = true;
    this.release?.();
  }
}

/** A holder over a fake builder, plus the list of everything it ever built. */
function window(configure: (built: FakeWorkbench) => void = () => {}) {
  const built: FakeWorkbench[] = [];
  const { notify, notices } = recorder();
  const holder = new WindowWorkbench<FakeWorkbench>({
    build: (): FakeWorkbench => {
      const created = new FakeWorkbench(built.length);
      configure(created);
      built.push(created);
      return created;
    },
    notify,
  });
  return { holder, built, notices };
}

/** Let every already-queued microtask run, which is where an unserialized rebuild would race. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 50; turn += 1) {
    await Promise.resolve();
  }
}

describe("the one Workbench a window holds", () => {
  it("builds and starts exactly one at open", () => {
    const { holder, built } = window();

    holder.open();

    assert.equal(built.length, 1);
    assert.equal(built[0]?.starts, 1);
    assert.equal(holder.current, built[0]);
  });

  it("reports an open that threw instead of failing the whole extension", async () => {
    // `open()` is the path *every* activation takes, and it used to be the one path with no error
    // handling: a throw out of `build()` (executable resolution) or `start()` (four tree
    // registrations, a content provider, two emitters) propagated out of `activate()`, VS Code
    // marked the extension failed, nothing reached the output channel, and the exports the
    // Extension Host suite reads were never returned. `reopen()` had been given exactly this
    // treatment; `open()` had not.
    const { holder, built, notices } = window((created) => {
      created.startFails = new Error("the view registration was refused");
    });

    assert.doesNotThrow(() => holder.open());

    assert.equal(holder.current, built[0], "the Workbench whose start threw is not disposable");
    assert.match(
      String(notices.filter((notice) => notice.level === "error")[0]?.message),
      /could not open/,
    );

    // And it is still a window that can be torn down, which is what holding it was for.
    const closing = holder.dispose();
    built[0]?.finishDisposal();
    await closing;
    assert.equal(built[0]?.disposed, true);
  });

  it("keeps tearing down when the notifier itself throws", async () => {
    // The chain's own silent failure. `notify` bottoms out in an output channel, and
    // `context.subscriptions` disposes that channel *before* the entry that disposes this holder,
    // so writing to it throws at exactly the moment the teardown runs. A throw from inside a body
    // left `queue` rejected, and a rejected tail skips every later `.then(onFulfilled)` -- the one
    // `dispose()` adds included. The window would stop rebuilding and stop stopping its service
    // children, saying nothing about either.
    const built: FakeWorkbench[] = [];
    const holder = new WindowWorkbench<FakeWorkbench>({
      build: (): FakeWorkbench => {
        const created = new FakeWorkbench(built.length);
        built.push(created);
        return created;
      },
      notify: (): never => {
        throw new Error("the output channel has been disposed");
      },
    });
    holder.open();

    const rebuilt = holder.rebuild();
    built[0]?.finishDisposal();
    await assert.doesNotReject(rebuilt);
    assert.equal(built.length, 2, "the rebuild never produced a replacement");

    const closing = holder.dispose();
    built[1]?.finishDisposal();
    await assert.doesNotReject(closing);

    assert.equal(holder.current, null);
    assert.deepEqual(
      built.map((each) => each.disposed),
      [true, true],
      "a service-owning Workbench was left running because a notice could not be written",
    );
  });

  it("builds one replacement for two folder changes that overlap", async () => {
    // The case that was broken. The second event arrives while the first teardown is still waiting
    // on a service child, sees no current Workbench, and -- unserialized -- builds and starts a
    // second one beside the first replacement: two sets of tree views over the same four view ids,
    // and a set of service processes nothing will ever dispose.
    const { holder, built } = window();
    holder.open();
    const first = built[0];
    assert.ok(first !== undefined);

    const one = holder.rebuild();
    const two = holder.rebuild();
    await settle();

    assert.equal(built.length, 1, "a second rebuild ran while the first was still tearing down");
    assert.equal(holder.current, null, "the window claims a Workbench it is still disposing");

    // The first teardown finally lets go: its replacement is built and started, and the *second*
    // rebuild then takes that replacement down in turn rather than building beside it.
    first.finishDisposal();
    await settle();

    assert.equal(built.length, 2, `built ${String(built.length)} Workbenches for one event`);
    assert.equal(built[1]?.starts, 1);
    assert.equal(built[1]?.disposals, 1, "the second rebuild did not take the first one's over");
    assert.equal(first.disposals, 1);

    built[1]?.finishDisposal();
    await Promise.all([one, two]);

    assert.equal(built.length, 3, "the queued second rebuild never ran");
    assert.equal(holder.current, built[2]);
    assert.equal(built[2]?.starts, 1);
    assert.deepEqual(
      built.map((each) => each.disposed),
      [true, true, false],
      "a Workbench was left running with nothing holding it",
    );
  });

  it("says the window reopened once per folder change", async () => {
    const { holder, built, notices } = window();
    holder.open();
    const rebuilt = holder.rebuild();
    built[0]?.finishDisposal();
    await rebuilt;

    assert.deepEqual(
      notices.filter((notice) => notice.message === REOPENED_MESSAGE),
      [{ level: "info", message: REOPENED_MESSAGE }],
    );
  });

  it("still reopens when the previous teardown fails, and says what failed", async () => {
    // Without this the window is left holding nothing: every command answers "not active", the
    // `xavet.state` key never moves again, and the throw surfaces as an unhandled rejection in the
    // extension host, because nobody holds the promise `onDidChangeWorkspaceFolders` fired.
    const { holder, built, notices } = window((created) => {
      if (created.index === 0) {
        created.disposeFails = new Error("the service child would not go");
      }
    });
    holder.open();

    const rebuilt = holder.rebuild();
    built[0]?.finishDisposal();
    await rebuilt;

    assert.equal(built.length, 2);
    assert.equal(holder.current, built[1]);
    assert.equal(built[1]?.starts, 1);
    const errors = notices.filter((notice) => notice.level === "error");
    assert.equal(errors.length, 1, JSON.stringify(notices));
    assert.match(String(errors[0]?.message), /would not go/);
  });

  it("keeps the Workbench whose start threw, so the window can still report and dispose it", async () => {
    const { holder, built, notices } = window((created) => {
      if (created.index === 1) {
        created.startFails = new Error("the view registration was refused");
      }
    });
    holder.open();

    const rebuilt = holder.rebuild();
    built[0]?.finishDisposal();
    await rebuilt;

    assert.equal(holder.current, built[1]);
    assert.match(
      String(notices.filter((notice) => notice.level === "error")[0]?.message),
      /could not reopen/,
    );
  });

  it("builds nothing after the window is disposed", async () => {
    // A folder change delivered as the window closes must not resurrect a Workbench behind the
    // teardown: nothing would ever dispose it, and its service children would outlive the editor
    // window that spawned them.
    const { holder, built } = window();
    holder.open();

    const closing = holder.dispose();
    const late = holder.rebuild();
    built[0]?.finishDisposal();
    await Promise.all([closing, late]);

    assert.equal(built.length, 1);
    assert.equal(holder.current, null);
    assert.equal(built[0]?.disposed, true);
  });

  it("disposes the Workbench a rebuild in flight is about to hand over", async () => {
    const { holder, built } = window();
    holder.open();
    const rebuilt = holder.rebuild();
    built[0]?.finishDisposal();
    await rebuilt;

    const closing = holder.dispose();
    built[1]?.finishDisposal();
    await closing;

    assert.equal(holder.current, null);
    assert.deepEqual(
      built.map((each) => each.disposed),
      [true, true],
    );
  });

  it("reports a teardown that failed rather than rejecting at the editor", async () => {
    // `deactivate()` hands this promise to VS Code, which logs a rejection and shows nothing.
    const { holder, built, notices } = window((created) => {
      created.disposeFails = new Error("the service child would not go");
    });
    holder.open();

    const closing = holder.dispose();
    built[0]?.finishDisposal();
    await assert.doesNotReject(closing);

    assert.match(
      String(notices.filter((notice) => notice.level === "error")[0]?.message),
      /could not be stopped cleanly/,
    );
  });
});
