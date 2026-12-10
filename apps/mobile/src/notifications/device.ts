import * as Notifications from "expo-notifications";
import { AndroidImportance } from "expo-notifications";
import { openDatabaseAsync } from "expo-sqlite";

import { DATABASE_NAME } from "../cache/store";
import { CHECKIN_CHANNEL_ID, CHECKIN_CHANNEL_NAME, type CheckinReminder } from "../domain/checkins";
import type { CheckinTap, Notifier, PermissionState } from "./notifier";
import { createSqliteReminderStore } from "./store";

// The phone's notifications through expo-notifications (ADR 035 decisions 7 to 12). Only local
// notifications are used: nothing is registered with a push service and no token is read, so
// nothing about a reminder leaves the phone.

const KIND = "checkin";

type Data = CheckinReminder & { kind: typeof KIND };

const permissionOf = (r: Notifications.NotificationPermissionsStatus): PermissionState => ({
  status: r.status === "granted" ? "granted" : r.status === "denied" ? "denied" : "undetermined",
  canAskAgain: r.canAskAgain,
});

const asReminder = (data: unknown): CheckinReminder | null => {
  const d = data as Partial<Data> | null | undefined;
  if (!d || d.kind !== KIND || typeof d.id !== "string" || typeof d.fireAt !== "number") {
    return null;
  }
  return d as CheckinReminder;
};

function asTap(response: Notifications.NotificationResponse | null): CheckinTap | null {
  if (!response) return null;
  const reminder = asReminder(response.notification.request.content.data);
  if (!reminder) return null;
  return {
    id: `${response.notification.request.identifier}@${response.notification.date}`,
    tripId: reminder.tripId,
    day: reminder.day,
    itemId: reminder.itemId,
  };
}

export function createDeviceNotifier(): Notifier {
  // A reminder is shown even while the app is open, with the sound of the channel.
  Notifications.setNotificationHandler({
    handleNotification: async (notification) => ({
      shouldShowBanner: asReminder(notification.request.content.data) !== null,
      shouldShowList: true,
      shouldPlaySound: true,
      shouldSetBadge: false,
    }),
  });

  let channel: Promise<unknown> | null = null;
  const ensureChannel = () => {
    channel ??= Notifications.setNotificationChannelAsync(CHECKIN_CHANNEL_ID, {
      name: CHECKIN_CHANNEL_NAME,
      importance: AndroidImportance.DEFAULT,
    }).catch((e: unknown) => {
      channel = null; // try again next time
      throw e;
    });
    return channel;
  };

  return {
    async permission() {
      return permissionOf(await Notifications.getPermissionsAsync());
    },
    async request() {
      await ensureChannel();
      return permissionOf(await Notifications.requestPermissionsAsync());
    },
    async scheduled() {
      const all = await Notifications.getAllScheduledNotificationsAsync();
      return all
        .map((n) => asReminder(n.content.data))
        .filter((r): r is CheckinReminder => r !== null);
    },
    async schedule(reminder) {
      await ensureChannel();
      // Replaces a reminder of the same flight.
      await Notifications.cancelScheduledNotificationAsync(reminder.id);
      await Notifications.scheduleNotificationAsync({
        identifier: reminder.id,
        content: {
          title: reminder.title,
          body: reminder.body,
          data: { ...reminder, kind: KIND },
        },
        // Approximate delivery: no exact-alarm permission is declared (ADR 035 decision 10).
        trigger: {
          type: Notifications.SchedulableTriggerInputTypes.DATE,
          date: reminder.fireAt,
          channelId: CHECKIN_CHANNEL_ID,
          delivery: "bestEffort",
        },
      });
    },
    async cancel(id) {
      await Notifications.cancelScheduledNotificationAsync(id);
    },
    onTap(listener) {
      const sub = Notifications.addNotificationResponseReceivedListener((response) => {
        const tap = asTap(response);
        if (tap) listener(tap);
      });
      return () => sub.remove();
    },
    async openedWith() {
      const tap = asTap(await Notifications.getLastNotificationResponseAsync());
      if (tap) await Notifications.clearLastNotificationResponseAsync();
      return tap;
    },
  };
}

/** The app's notifier and the reminder settings kept on this phone (in the same SQLite file as the
 * cache and the documents). */
export const deviceNotifier = createDeviceNotifier();
export const deviceReminderStore = createSqliteReminderStore(() =>
  openDatabaseAsync(DATABASE_NAME),
);
