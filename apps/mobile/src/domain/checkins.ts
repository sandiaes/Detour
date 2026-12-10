import type { Itinerary, Item, Trip } from "@detour/shared";

import { formatDate } from "../util/format";
import { flightLabel, zoneTimeName } from "./flights";

// The check-in reminder (ADR 035 decisions 7 to 11): a notification scheduled on the phone for the
// flight's departure minus the user's hours. Everything here is pure: which reminders the plan
// calls for, what each says, and what has to change on the phone to match. The phone never works
// out a time zone: the instant of the departure is the server's `flight.departure_at`.

/** On by default, 48 hours before departure (owner decision 1 of ADR 035). */
export const DEFAULT_REMINDER_HOURS = 48;
/** Whole hours, 1 to 72 (decision 7). */
export const MIN_REMINDER_HOURS = 1;
export const MAX_REMINDER_HOURS = 72;

/** Android keeps every scheduled notification, but the iPhone build will keep only 64, so the app
 * never holds more than the soonest few; the rest are scheduled as the app runs again. */
export const MAX_SCHEDULED_REMINDERS = 50;

/** The channel the reminders are posted to, so the user can mute it in Android's settings. */
export const CHECKIN_CHANNEL_ID = "checkin-reminders";
export const CHECKIN_CHANNEL_NAME = "Check-in reminders";

const HOUR_MS = 3_600_000;

/** What the user chose for one flight on this phone: hours before departure, or off. A flight with
 * no row has the default. */
export type ReminderSetting = {
  itemId: string;
  tripId: string;
  /** Null: the user turned the reminder off. */
  hours: number | null;
};

/** What the phone is asked to show, and when. Kept in the scheduled notification's own data, so the
 * set on the phone can be read back and compared with the plan. */
export type CheckinReminder = {
  /** `checkin:<item id>`: one reminder per flight, so scheduling again replaces it. */
  id: string;
  /** Epoch milliseconds. */
  fireAt: number;
  title: string;
  body: string;
  tripId: string;
  itineraryId: string;
  itemId: string;
  /** 1-based day of the plan, where a tap goes. */
  day: number;
};

export const reminderId = (itemId: string) => `checkin:${itemId}`;

/** Whole hours from 1 to 72 as typed; null when it is not one. */
export function parseReminderHours(text: string): number | null {
  const t = text.trim();
  if (!/^\d{1,3}$/.test(t)) return null;
  const n = Number(t);
  return n >= MIN_REMINDER_HOURS && n <= MAX_REMINDER_HOURS ? n : null;
}

/** The hours a flight has on this phone: the stored choice, or the default when there is none. */
export function hoursFor(setting: ReminderSetting | undefined): number | null {
  return setting ? setting.hours : DEFAULT_REMINDER_HOURS;
}

/** "Check in for TP 1234 to Rome: departs 10:05 Lisbon time, Sat 1 May" (a fixed template, ADR 035
 * decision 7); without a flight number, "Check in for your flight to Rome". Detour knows no
 * airline's rules, so no link and no deadline are added. */
export function reminderText(item: Item, date: string | null): { title: string; body: string } {
  const flight = item.transport?.flight;
  const label = flightLabel(flight);
  const to = item.transport?.to_name ?? "";
  const target = label ? `${label} to ${to}` : `your flight to ${to}`;
  const clock = item.start_time ? item.start_time.slice(0, 5) : null;
  const where = zoneTimeName(flight?.departure_tz);
  const when = [
    clock ? `${clock}${where ? ` ${where}` : ""}` : null,
    date ? formatDate(date, false) : null,
  ]
    .filter(Boolean)
    .join(", ");
  const sentence = `Check in for ${target}`;
  return {
    title: "Check-in reminder",
    body: when ? `${sentence}: departs ${when}` : sentence,
  };
}

export type PlanInput = { trip: Trip; plan: Itinerary };

/**
 * The reminders the plans call for, soonest first: every flight leg of a current trip's active plan
 * that has a departure instant (so a day's date, a start time and a departure zone), whose setting
 * is on and whose time is still ahead. A past trip has none (ADR 035 decision 9).
 */
export function planReminders(
  plans: PlanInput[],
  settings: Map<string, ReminderSetting>,
  nowMs: number,
): CheckinReminder[] {
  const out: CheckinReminder[] = [];
  for (const { trip, plan } of plans) {
    if (trip.status !== "active") continue;
    for (const day of plan.days) {
      for (const item of day.items) {
        if (item.type !== "transport" || item.transport?.mode !== "flight") continue;
        const departure = item.transport.flight?.departure_at;
        const at = departure ? Date.parse(departure) : NaN;
        const hours = hoursFor(settings.get(item.id));
        if (Number.isNaN(at) || hours === null) continue;
        const fireAt = at - hours * HOUR_MS;
        if (!(fireAt > nowMs)) continue;
        out.push({
          id: reminderId(item.id),
          fireAt,
          ...reminderText(item, day.date ?? null),
          tripId: trip.id,
          itineraryId: plan.id,
          itemId: item.id,
          day: day.day_index,
        });
      }
    }
  }
  return out.sort((a, b) => a.fireAt - b.fireAt || (a.id < b.id ? -1 : 1));
}

export const sameReminder = (a: CheckinReminder, b: CheckinReminder) =>
  a.id === b.id &&
  a.fireAt === b.fireAt &&
  a.title === b.title &&
  a.body === b.body &&
  a.tripId === b.tripId &&
  a.itineraryId === b.itineraryId &&
  a.itemId === b.itemId &&
  a.day === b.day;

export type ReminderChanges = {
  cancel: string[];
  schedule: CheckinReminder[];
};

/**
 * What to change on the phone so its reminders are the plans' (ADR 035 decision 9): cancel what no
 * longer matches, schedule what is missing or different.
 *
 * `trips` is the list of the person's trips as last read and `known` the trips whose plan could be
 * read as well. A reminder of a trip that is gone from the list is cancelled; a reminder of a trip
 * whose plan could not be read (offline, no copy) is left alone, so a bad connection never wipes
 * the set.
 */
export function reminderChanges(input: {
  wanted: CheckinReminder[];
  scheduled: CheckinReminder[];
  tripIds: Set<string>;
  known: Set<string>;
  /** False until the user has allowed notifications: nothing can be shown, so nothing is added. */
  canSchedule: boolean;
}): ReminderChanges {
  const wanted = new Map(input.wanted.map((r) => [r.id, r]));
  const have = new Map(input.scheduled.map((r) => [r.id, r]));
  const cancel: string[] = [];
  for (const r of input.scheduled) {
    const trip = r.tripId;
    const gone = !input.tripIds.has(trip);
    const decided = input.known.has(trip);
    const current = wanted.get(r.id);
    if (gone || (decided && (!current || !sameReminder(current, r)))) cancel.push(r.id);
  }
  // Only the soonest few are held on the phone (MAX_SCHEDULED_REMINDERS).
  const kept = input.canSchedule ? input.wanted.slice(0, MAX_SCHEDULED_REMINDERS) : [];
  const schedule = kept.filter((r) => {
    const held = have.get(r.id);
    return !held || !sameReminder(r, held) || cancel.includes(r.id);
  });
  return { cancel, schedule };
}
