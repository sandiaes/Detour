import type { CheckinReminder } from "../domain/checkins";
import type { CheckinTap, Notifier, PermissionState } from "../notifications/notifier";

// A phone's notification system with a clock the test moves (ADR 035: "a reminder fires on time in a
// test with a fake clock"). A reminder scheduled for a time fires when the clock reaches it, once,
// unless it was cancelled or replaced first, and is shown only if notifications are allowed.

export type FakeNotifier = Notifier & {
  /** The fake clock, epoch milliseconds; pass `notifier.now` to the provider. */
  now: () => number;
  /** Move the clock forward to a time, firing every reminder that falls due on the way. */
  advanceTo: (ms: number) => void;
  /** What was shown, in order. */
  fired: CheckinReminder[];
  /** Every schedule and cancel that reached the phone, in order ("schedule checkin:x"). */
  log: string[];
  /** How many times the permission prompt was shown. */
  asked: () => number;
  /** The user taps a shown reminder while the app runs. */
  tap: (reminder: CheckinReminder) => void;
  /** The app was opened by a tap on a reminder. */
  openWith: (reminder: CheckinReminder) => void;
  /** The permission as the phone's settings have it. */
  setPermission: (state: PermissionState) => void;
};

export function createFakeNotifier(
  options: {
    start?: number;
    permission?: PermissionState["status"];
    canAskAgain?: boolean;
    /** What the user answers when the prompt is shown. */
    answer?: "granted" | "denied";
  } = {},
): FakeNotifier {
  let time = options.start ?? Date.UTC(2027, 3, 20, 9, 0, 0);
  let permission: PermissionState = {
    status: options.permission ?? "granted",
    canAskAgain: options.canAskAgain ?? true,
  };
  let prompts = 0;
  const waiting = new Map<string, CheckinReminder>();
  const listeners = new Set<(tap: CheckinTap) => void>();
  let opened: CheckinTap | null = null;
  let taps = 0;
  const fired: CheckinReminder[] = [];
  const log: string[] = [];
  const tapOf = (r: CheckinReminder): CheckinTap => ({
    id: `${r.id}#${++taps}`,
    tripId: r.tripId,
    day: r.day,
    itemId: r.itemId,
  });
  return {
    now: () => time,
    advanceTo(ms) {
      if (ms < time) throw new Error("The fake clock only moves forward");
      for (const r of [...waiting.values()].sort((a, b) => a.fireAt - b.fireAt)) {
        if (r.fireAt <= ms) {
          waiting.delete(r.id);
          if (permission.status === "granted") fired.push(r);
        }
      }
      time = ms;
    },
    fired,
    log,
    asked: () => prompts,
    async permission() {
      return { ...permission };
    },
    async request() {
      prompts += 1;
      const granted = (options.answer ?? "granted") === "granted";
      permission = granted
        ? { status: "granted", canAskAgain: true }
        : { status: "denied", canAskAgain: prompts < 2 };
      return { ...permission };
    },
    async scheduled() {
      return [...waiting.values()].map((r) => ({ ...r }));
    },
    async schedule(reminder) {
      log.push(`schedule ${reminder.id}`);
      waiting.set(reminder.id, { ...reminder });
    },
    async cancel(id) {
      log.push(`cancel ${id}`);
      waiting.delete(id);
    },
    onTap(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    async openedWith() {
      const tap = opened;
      opened = null;
      return tap;
    },
    tap(reminder) {
      const tap = tapOf(reminder);
      for (const l of [...listeners]) l(tap);
    },
    openWith(reminder) {
      opened = tapOf(reminder);
    },
    setPermission(state) {
      permission = state;
    },
  };
}
