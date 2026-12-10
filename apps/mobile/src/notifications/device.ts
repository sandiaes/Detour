import * as Notifications from "expo-notifications";
import { AndroidImportance } from "expo-notifications";
import { openDatabaseAsync } from "expo-sqlite";

import { DATABASE_NAME } from "../cache/store";
import { CHECKIN_CHANNEL_ID, CHECKIN_CHANNEL_NAME, type CheckinReminder } from "../domain/checkins";
import {
  ALERT_CHANNEL_ID,
  ALERT_CHANNEL_NAME,
  classifyTokenError,
  readAlertData,
} from "../domain/pushAlerts";
import type { CheckinTap, Notifier, PermissionState } from "./notifier";
import type { Pusher } from "./push";
import { createSqliteReminderStore } from "./store";

// The phone's notifications through expo-notifications (ADR 035 decisions 7 to 12). The check-in
// reminders are local notifications: nothing about a reminder leaves the phone. Flight alerts
// (ADR 037) arrive as push messages from the server through FCM; the phone is registered with
// Firebase only after the user turns "Flight alerts on this phone" on (`createDevicePusher`).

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

/** The data a push message carried: Android hands it over in the content, and for a message the
 * system showed itself, in the remote message. */
function alertData(request: Notifications.NotificationRequest): unknown {
  const trigger = request.trigger as { remoteMessage?: { data?: unknown } } | null;
  const remote =
    trigger && typeof trigger === "object" ? (trigger.remoteMessage?.data ?? null) : null;
  return { ...(remote as object | null), ...(request.content.data as object | null) };
}

function asTap(response: Notifications.NotificationResponse | null): CheckinTap | null {
  if (!response) return null;
  const request = response.notification.request;
  const id = `${request.identifier}@${response.notification.date}`;
  const reminder = asReminder(request.content.data);
  if (reminder) {
    return { id, tripId: reminder.tripId, day: reminder.day, itemId: reminder.itemId };
  }
  // A tap on a flight alert opens the trip on that day, like a check-in reminder (ADR 037).
  const alert = readAlertData(alertData(request));
  return alert ? { id, tripId: alert.tripId, day: alert.day, itemId: alert.itemId } : null;
}

export function createDeviceNotifier(): Notifier {
  // A reminder or a flight alert is shown even while the app is open, with the sound of its channel.
  Notifications.setNotificationHandler({
    handleNotification: async (notification) => ({
      shouldShowBanner:
        asReminder(notification.request.content.data) !== null ||
        readAlertData(alertData(notification.request)) !== null,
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

/** The phone's push registration for flight alerts (ADR 037): the raw FCM token. */
export function createDevicePusher(): Pusher {
  return {
    async ensureChannel() {
      await Notifications.setNotificationChannelAsync(ALERT_CHANNEL_ID, {
        name: ALERT_CHANNEL_NAME,
        // The alerts are time-sensitive: they sound and show at once.
        importance: AndroidImportance.HIGH,
      });
    },
    async getToken() {
      try {
        const token = await Notifications.getDevicePushTokenAsync();
        const value = typeof token.data === "string" ? token.data : "";
        if (!value) return { ok: false, reason: "failed" };
        return { ok: true, token: value };
      } catch (e) {
        // The error's text is never kept or shown: only what kind of failure it was.
        return { ok: false, reason: classifyTokenError(e) };
      }
    },
    onTokenChange(listener) {
      const sub = Notifications.addPushTokenListener((token) => {
        if (typeof token.data === "string" && token.data) listener(token.data);
      });
      return () => sub.remove();
    },
  };
}

/** The app's notifier and the reminder settings kept on this phone (in the same SQLite file as the
 * cache and the documents). */
export const deviceNotifier = createDeviceNotifier();
export const devicePusher = createDevicePusher();
export const deviceReminderStore = createSqliteReminderStore(() =>
  openDatabaseAsync(DATABASE_NAME),
);
