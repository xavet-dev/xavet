/**
 * The trust decision (M2Db-2, Task 4).
 *
 * The one place this plan can get security wrong is executing something on behalf of a workspace it
 * has no reason to believe. An assessment workspace holds content derived from the system under
 * assessment, and the Workbench spawns a local service to read it, so an untrusted folder gets the
 * conservative half of M2Dc's full Restricted Mode work: register nothing, spawn nothing.
 *
 * **Why the manifest says `"limited"` and not `false`.** Both values stop an untrusted workspace
 * from being served. Only one of them leaves the extension able to *say* so: `false` disables the
 * extension outright, so it never activates, has no voice in the trust UI beyond the manifest's own
 * description, and cannot be observed by any in-process test. `"limited"` activates and is expected
 * to restrict itself -- which is a claim a unit test over the {@link TrustFlag} port below can make
 * for free, and an Extension Host test can confirm at the registration level.
 *
 * The port mirrors exactly two pieces of the editor API -- `workspace.isTrusted` and
 * `onDidGrantWorkspaceTrust` -- and nothing here imports `vscode`: `extension.ts` constructs it.
 * The grant half is not decoration. A user who grants trust at the prompt expects the views to come
 * up; an extension that needed a window reload afterwards would make the prompt feel broken.
 */

/** Something that can be unsubscribed. Structurally what `vscode.Disposable` already is. */
export interface Disposable {
  dispose(): void;
}

/**
 * Whether this window trusts its workspace, and a way to hear when that changes.
 *
 * Trust is granted, never withdrawn, within the life of a window -- VS Code reloads to un-trust --
 * so there is one event and it fires at most once.
 */
export interface TrustFlag {
  readonly isTrusted: boolean;
  onDidGrantTrust(listener: () => void): Disposable;
}

/**
 * What an untrusted window is told.
 *
 * Written once, here, so the state the unit tier asserts and the state the user reads are the same
 * string. It names trust explicitly: a message that only says "unavailable" leaves the user with
 * nothing to do about it.
 */
export const TRUST_REQUIRED_MESSAGE =
  "The XAVET Assessor Workbench is waiting for you to trust this folder. Until then it registers " +
  "no view and starts no service process: an assessment workspace holds content derived from the " +
  "system under assessment, and reading it means running a local service. Grant workspace trust " +
  "to bring the read-only views up -- no reload is needed.";

/** The gate's answer: proceed, or explain what is missing. */
export type TrustDecision =
  | { readonly kind: "trusted" }
  | { readonly kind: "trust-required"; readonly message: string };

/** Read the flag, once, and turn it into something with a message attached. */
export function decideTrust(flag: TrustFlag): TrustDecision {
  return flag.isTrusted
    ? { kind: "trusted" }
    : { kind: "trust-required", message: TRUST_REQUIRED_MESSAGE };
}

/** A subscription that was never made, so callers have one thing to dispose either way. */
const NOTHING_TO_DISPOSE: Disposable = Object.freeze({ dispose(): void {} });

/**
 * Run `listener` the first time trust is granted, and not at all if it already has been.
 *
 * "Not at all if it already has been" is the useful half: a trusted window has nothing to wait for,
 * and a callback that fired anyway would run the trusted path twice. The listener is guarded to
 * fire once and unsubscribes itself, so a host that emits the event more than once cannot register
 * a second set of views.
 */
export function whenTrustGranted(flag: TrustFlag, listener: () => void): Disposable {
  if (flag.isTrusted) {
    return NOTHING_TO_DISPOSE;
  }

  let done = false;
  let subscription: Disposable | null = null;
  // `done` is set here too, not only when the grant fires: unsubscribing is a request to the host,
  // and a host that delivers one more event afterwards -- or a caller disposing from inside a
  // handler -- must not be able to run the listener anyway. The flag is the guarantee; the
  // unsubscribe is the optimisation.
  const dispose = (): void => {
    done = true;
    const held = subscription;
    subscription = null;
    held?.dispose();
  };

  subscription = flag.onDidGrantTrust(() => {
    if (done) {
      return;
    }
    dispose();
    listener();
  });

  return { dispose };
}
