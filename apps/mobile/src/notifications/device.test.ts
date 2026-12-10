import * as Notifications from "expo-notifications";

import { CHECKIN_CHANNEL_ID, type CheckinReminder } from "../domain/checkins";
import { createDeviceNotifier } from "./device";

// The expo-notifications calls behind the notifier, with the native module mocked (jest.setup.js):
// what is asked of Android, in what order, and how a delivered notification is read back.

const mock = Notifications as unknown as Record<string, jest.Mock>;

const reminder: CheckinReminder = {
  id: "checkin:fl1",
  fireAt: Date.UTC(2027, 3, 29, 20, 0, 0),
  title: "Check-in reminder",
  body: "Check in for TP 1234 to Rome",
  tripId: "t1",
  itineraryId: "p1",
  itemId: "fl1",
  day: 1,
};

beforeEach(() => {
  jest.clearAllMocks();
  mock.setNotificationChannelAsync!.mockResolvedValue({});
  mock.getPermissionsAsync!.mockResolvedValue({
    status: "undetermined",
    granted: false,
    canAskAgain: true,
  });
  mock.requestPermissionsAsync!.mockResolvedValue({
    status: "granted",
    granted: true,
    canAskAgain: true,
  });
  mock.cancelScheduledNotificationAsync!.mockResolvedValue(undefined);
  mock.scheduleNotificationAsync!.mockResolvedValue("checkin:fl1");
});

test("the permission is read, and asked for only after the channel exists", async () => {
  const notifier = createDeviceNotifier();
  expect(await notifier.permission()).toEqual({ status: "undetermined", canAskAgain: true });
  expect(mock.requestPermissionsAsync).not.toHaveBeenCalled();
  expect(await notifier.request()).toEqual({ status: "granted", canAskAgain: true });
  // Android 13 and later show the prompt only once a channel exists.
  expect(mock.setNotificationChannelAsync).toHaveBeenCalledWith(
    CHECKIN_CHANNEL_ID,
    expect.objectContaining({ name: "Check-in reminders" }),
  );
  expect(mock.setNotificationChannelAsync!.mock.invocationCallOrder[0]).toBeLessThan(
    mock.requestPermissionsAsync!.mock.invocationCallOrder[0]!,
  );
});

test("a reminder is scheduled once for its time, on the channel, with approximate delivery", async () => {
  const notifier = createDeviceNotifier();
  await notifier.schedule(reminder);
  await notifier.schedule({ ...reminder, fireAt: reminder.fireAt + 3_600_000 });
  // Replaced, not added: the same identifier is cancelled first.
  expect(mock.cancelScheduledNotificationAsync).toHaveBeenCalledWith("checkin:fl1");
  expect(mock.scheduleNotificationAsync).toHaveBeenCalledTimes(2);
  const request = mock.scheduleNotificationAsync!.mock.calls[0]![0];
  expect(request).toEqual({
    identifier: "checkin:fl1",
    content: {
      title: "Check-in reminder",
      body: "Check in for TP 1234 to Rome",
      data: { ...reminder, kind: "checkin" },
    },
    trigger: {
      type: "date",
      date: reminder.fireAt,
      channelId: CHECKIN_CHANNEL_ID,
      delivery: "bestEffort", // never an exact alarm (ADR 035 decision 10)
    },
  });
  expect(mock.setNotificationChannelAsync).toHaveBeenCalledTimes(1);
});

test("what is waiting on the phone is read back; other notifications are not ours", async () => {
  mock.getAllScheduledNotificationsAsync!.mockResolvedValue([
    { identifier: "checkin:fl1", content: { data: { ...reminder, kind: "checkin" } } },
    { identifier: "other", content: { data: { kind: "something-else" } } },
    { identifier: "bare", content: { data: {} } },
  ]);
  const notifier = createDeviceNotifier();
  expect(await notifier.scheduled()).toEqual([{ ...reminder, kind: "checkin" }]);
  await notifier.cancel("checkin:fl1");
  expect(mock.cancelScheduledNotificationAsync).toHaveBeenCalledWith("checkin:fl1");
});

const response = (data: unknown, id = "checkin:fl1") => ({
  notification: { date: 1_800_000_000, request: { identifier: id, content: { data } } },
  actionIdentifier: "expo.modules.notifications.actions.DEFAULT",
});

test("a tap on a reminder says which trip, day and flight; any other tap is ignored", async () => {
  let handler: ((r: unknown) => void) | undefined;
  const remove = jest.fn();
  mock.addNotificationResponseReceivedListener!.mockImplementation((fn: (r: unknown) => void) => {
    handler = fn;
    return { remove };
  });
  const taps: unknown[] = [];
  const stop = createDeviceNotifier().onTap((t) => taps.push(t));
  handler!(response({ ...reminder, kind: "checkin" }));
  handler!(response({ kind: "something-else" }, "other"));
  expect(taps).toEqual([{ id: "checkin:fl1@1800000000", tripId: "t1", day: 1, itemId: "fl1" }]);
  stop();
  expect(remove).toHaveBeenCalled();
});

test("the app opened by a reminder reads it once and clears it", async () => {
  mock.getLastNotificationResponseAsync!.mockResolvedValueOnce(
    response({ ...reminder, kind: "checkin" }),
  );
  mock.clearLastNotificationResponseAsync!.mockResolvedValue(undefined);
  const notifier = createDeviceNotifier();
  expect(await notifier.openedWith()).toMatchObject({ tripId: "t1", day: 1, itemId: "fl1" });
  expect(mock.clearLastNotificationResponseAsync).toHaveBeenCalledTimes(1);
  mock.getLastNotificationResponseAsync!.mockResolvedValueOnce(null);
  expect(await notifier.openedWith()).toBeNull();
});

test("a failed channel is tried again next time", async () => {
  mock.setNotificationChannelAsync!.mockRejectedValueOnce(new Error("boom"));
  const notifier = createDeviceNotifier();
  await expect(notifier.request()).rejects.toThrow("boom");
  await expect(notifier.request()).resolves.toMatchObject({ status: "granted" });
});
