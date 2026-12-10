import type { Itinerary } from "@detour/shared";

import { ESSENTIALS_ID, TRIP_ID, makeFlight, makeItinerary, makeTrip } from "../testing/fixtures";
import {
  type CheckinReminder,
  DEFAULT_REMINDER_HOURS,
  MAX_SCHEDULED_REMINDERS,
  type ReminderSetting,
  hoursFor,
  parseReminderHours,
  planReminders,
  reminderChanges,
  reminderId,
  reminderText,
} from "./checkins";

// The check-in reminder's rules (ADR 035 decisions 7 to 11), without a phone: which reminders a plan
// calls for, what they say, and what has to change to make the phone match.

const HOUR = 3_600_000;
// makeFlight: Lisbon 21:00 on 2027-05-01, which is 20:00 UTC.
const DEPARTURE = Date.UTC(2027, 4, 1, 20, 0, 0);
const NOW = Date.UTC(2027, 3, 20, 9, 0, 0);

function planWith(...flights: ReturnType<typeof makeFlight>[]): Itinerary {
  const plan = makeItinerary("essentials", { status: "selected" });
  plan.days[0]!.items.push(...flights);
  return plan;
}
const trip = (over = {}) => makeTrip({ selected_itinerary_id: ESSENTIALS_ID, ...over });
const settings = (...s: ReminderSetting[]) => new Map(s.map((x) => [x.itemId, x]));

describe("which reminders a plan calls for", () => {
  test("a flight with a departure has one, 48 h before, with no setting stored", () => {
    const [r, ...rest] = planReminders(
      [{ trip: trip(), plan: planWith(makeFlight()) }],
      settings(),
      NOW,
    );
    expect(rest).toEqual([]);
    expect(r).toMatchObject({
      id: "checkin:fl1",
      fireAt: DEPARTURE - DEFAULT_REMINDER_HOURS * HOUR,
      tripId: TRIP_ID,
      itineraryId: ESSENTIALS_ID,
      itemId: "fl1",
      day: 1,
    });
  });

  test("the user's hours replace the default, and off means none", () => {
    const plans = [{ trip: trip(), plan: planWith(makeFlight()) }];
    const hours = planReminders(
      plans,
      settings({ itemId: "fl1", tripId: TRIP_ID, hours: 24 }),
      NOW,
    );
    expect(hours[0]?.fireAt).toBe(DEPARTURE - 24 * HOUR);
    const off = planReminders(
      plans,
      settings({ itemId: "fl1", tripId: TRIP_ID, hours: null }),
      NOW,
    );
    expect(off).toEqual([]);
  });

  test("no reminder without a departure instant (a missing zone, start or date)", () => {
    const plans = [{ trip: trip(), plan: planWith(makeFlight({}, { departure_at: null })) }];
    expect(planReminders(plans, settings(), NOW)).toEqual([]);
  });

  test("a reminder whose time has passed is not scheduled (a flight less than 48 h away)", () => {
    const plans = [{ trip: trip(), plan: planWith(makeFlight()) }];
    expect(planReminders(plans, settings(), DEPARTURE - 47 * HOUR)).toEqual([]);
    expect(planReminders(plans, settings(), DEPARTURE - 48 * HOUR - 1)).toHaveLength(1);
    // The moment itself is not ahead any more.
    expect(planReminders(plans, settings(), DEPARTURE - 48 * HOUR)).toEqual([]);
  });

  test("a past trip has no reminders, and a train is not a flight", () => {
    const plan = planWith(makeFlight());
    expect(planReminders([{ trip: trip({ status: "past" }), plan }], settings(), NOW)).toEqual([]);
    const train = makeFlight({ id: "tr1" });
    train.transport!.mode = "train";
    expect(planReminders([{ trip: trip(), plan: planWith(train) }], settings(), NOW)).toEqual([]);
  });

  test("the soonest comes first, ties broken by id", () => {
    const later = makeFlight({ id: "b" }, { departure_at: "2027-05-03T08:00:00Z" });
    const same2 = makeFlight({ id: "z" });
    const same1 = makeFlight({ id: "a" });
    const ids = planReminders(
      [{ trip: trip(), plan: planWith(later, same2, same1) }],
      settings(),
      NOW,
    ).map((r) => r.itemId);
    expect(ids).toEqual(["a", "z", "b"]);
  });
});

describe("what a reminder says", () => {
  test("the fixed template with the flight, the clock in the departure zone and the date", () => {
    expect(reminderText(makeFlight(), "2027-05-01")).toEqual({
      title: "Check-in reminder",
      body: "Check in for TP 1234 to Rome: departs 21:00 Lisbon time, Sat 1 May",
    });
  });

  test("without a flight number it names the flight by where it goes", () => {
    const f = makeFlight({}, { carrier: null, number: null });
    expect(reminderText(f, "2027-05-01").body).toBe(
      "Check in for your flight to Rome: departs 21:00 Lisbon time, Sat 1 May",
    );
  });

  test("a missing date or clock is left out, never invented", () => {
    expect(reminderText(makeFlight({ start_time: null }), null).body).toBe(
      "Check in for TP 1234 to Rome",
    );
  });
});

describe("the hours", () => {
  test.each([
    ["48", 48],
    [" 1 ", 1],
    ["72", 72],
    ["0", null],
    ["73", null],
    ["", null],
    ["2.5", null],
    ["abc", null],
  ])("%j reads as %j", (text, hours) => {
    expect(parseReminderHours(text)).toBe(hours);
  });

  test("a flight with no stored choice has the default; a stored off stays off", () => {
    expect(hoursFor(undefined)).toBe(DEFAULT_REMINDER_HOURS);
    expect(hoursFor({ itemId: "x", tripId: "t", hours: null })).toBeNull();
    expect(hoursFor({ itemId: "x", tripId: "t", hours: 6 })).toBe(6);
  });
});

describe("what has to change on the phone", () => {
  const rem = (over: Partial<CheckinReminder> = {}): CheckinReminder => ({
    id: reminderId("fl1"),
    fireAt: DEPARTURE - 48 * HOUR,
    title: "Check-in reminder",
    body: "Check in for TP 1234 to Rome",
    tripId: TRIP_ID,
    itineraryId: ESSENTIALS_ID,
    itemId: "fl1",
    day: 1,
    ...over,
  });
  const base = {
    tripIds: new Set([TRIP_ID]),
    known: new Set([TRIP_ID]),
    canSchedule: true,
  };

  test("a missing reminder is scheduled, a matching one is left alone", () => {
    expect(reminderChanges({ ...base, wanted: [rem()], scheduled: [] })).toEqual({
      cancel: [],
      schedule: [rem()],
    });
    expect(reminderChanges({ ...base, wanted: [rem()], scheduled: [rem()] })).toEqual({
      cancel: [],
      schedule: [],
    });
  });

  test("a reminder for a leg that was removed is cancelled", () => {
    expect(reminderChanges({ ...base, wanted: [], scheduled: [rem()] })).toEqual({
      cancel: ["checkin:fl1"],
      schedule: [],
    });
  });

  test("a changed time is moved: cancelled and scheduled again at the new time", () => {
    const moved = rem({ fireAt: DEPARTURE - 48 * HOUR + 2 * HOUR });
    expect(reminderChanges({ ...base, wanted: [moved], scheduled: [rem()] })).toEqual({
      cancel: ["checkin:fl1"],
      schedule: [moved],
    });
  });

  test("a changed text or day is also replaced", () => {
    const other = rem({ body: "Check in for TP 1234 to Rome: departs 10:05 Lisbon time" });
    expect(reminderChanges({ ...base, wanted: [other], scheduled: [rem()] }).schedule).toEqual([
      other,
    ]);
    expect(
      reminderChanges({ ...base, wanted: [rem({ day: 2 })], scheduled: [rem()] }).schedule,
    ).toHaveLength(1);
  });

  test("a reminder of a trip that is gone is cancelled", () => {
    const changes = reminderChanges({
      ...base,
      tripIds: new Set(),
      known: new Set(),
      wanted: [],
      scheduled: [rem()],
    });
    expect(changes.cancel).toEqual(["checkin:fl1"]);
  });

  test("a trip whose plan could not be read keeps its reminders (a bad connection wipes nothing)", () => {
    const changes = reminderChanges({
      ...base,
      known: new Set(),
      wanted: [],
      scheduled: [rem()],
    });
    expect(changes).toEqual({ cancel: [], schedule: [] });
  });

  test("without the permission nothing is scheduled, but stale reminders are still cancelled", () => {
    expect(
      reminderChanges({ ...base, canSchedule: false, wanted: [rem()], scheduled: [] }),
    ).toEqual({ cancel: [], schedule: [] });
    expect(
      reminderChanges({ ...base, canSchedule: false, wanted: [], scheduled: [rem()] }).cancel,
    ).toEqual(["checkin:fl1"]);
  });

  test("only the soonest few are held", () => {
    const wanted = Array.from({ length: MAX_SCHEDULED_REMINDERS + 5 }, (_, i) =>
      rem({ id: `checkin:f${i}`, itemId: `f${i}`, fireAt: DEPARTURE + i * HOUR }),
    );
    const { schedule } = reminderChanges({ ...base, wanted, scheduled: [] });
    expect(schedule).toHaveLength(MAX_SCHEDULED_REMINDERS);
    expect(schedule[0]?.itemId).toBe("f0");
  });
});
