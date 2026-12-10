import type { CheckinReminder } from "../domain/checkins";

// What the app needs from the phone's notification system (ADR 035 decisions 7 to 11), as a small
// interface so the scheduler and the screens are tested with a fake clock and a fake phone
// (testing/fakeNotifier.ts) and never reach the native module.

export type PermissionState = {
  /** `granted`: notifications can be shown. `undetermined`: never asked. `denied`: refused, or
   * switched off in Android's settings. */
  status: "granted" | "undetermined" | "denied";
  /** False once Android will no longer show its prompt: only the settings can allow them. */
  canAskAgain: boolean;
};

/** A tap on a reminder: where it opens. */
export type CheckinTap = {
  /** Unique per delivered notification, so one tap is handled once. */
  id: string;
  tripId: string;
  day: number;
  itemId: string;
};

export interface Notifier {
  permission(): Promise<PermissionState>;
  /** Creates the channel, then asks Android for the permission (a channel must exist before the
   * prompt appears on Android 13 and later). */
  request(): Promise<PermissionState>;
  /** The check-in reminders waiting on the phone, as they were scheduled. */
  scheduled(): Promise<CheckinReminder[]>;
  /** Schedules one reminder for its time; one with the same id is replaced. */
  schedule(reminder: CheckinReminder): Promise<void>;
  cancel(id: string): Promise<void>;
  /** Called when the user taps a reminder while the app runs. Returns the way to stop listening. */
  onTap(listener: (tap: CheckinTap) => void): () => void;
  /** The reminder the app was opened with, if it was opened by one (a cold start). */
  openedWith(): Promise<CheckinTap | null>;
}
