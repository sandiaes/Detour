import type { FlightStatus, FlightStatusView } from "@detour/shared";

import { ApiError, describeError } from "../api/unwrap";
import { formatDate, formatInstantClock, formatMinutes } from "../util/format";
import type { BadgeTone } from "../components/ds";

// A flight's status as the server reports it (ADR 036, step 4): the words are fixed templates and
// say no more than the provider did. Whatever the provider did not give reads "not known yet"
// (hard constraint 5). The phone does no time-zone arithmetic: it shows how late the flight is in
// minutes (the provider's `delay`) and when the server last asked, on the phone's own clock. The
// provider's clock times stay in the snapshot but are not shown here: which clock they are on is
// the snapshot's `time_basis`, still open until real responses settle it.

export const NOT_KNOWN = "not known yet";
export const SOURCE_NAME = "aviationstack";

type State = FlightStatus["status"];

/** The chip's word, and its tone. The tone only helps: the word carries the meaning. */
export const STATUS_CHIP: Record<State, { label: string; tone: BadgeTone }> = {
  scheduled: { label: "Scheduled", tone: "neutral" },
  active: { label: "Departed", tone: "primary" },
  landed: { label: "Landed", tone: "primary" },
  cancelled: { label: "Cancelled", tone: "danger" },
  diverted: { label: "Diverted", tone: "warning" },
  incident: { label: "Incident", tone: "warning" },
  unknown: { label: "Status unknown", tone: "neutral" },
};

/** ADR 036 decision 6: what the provider's "incident" means for the traveller. */
export const INCIDENT_NOTE = "The provider reports an incident: check with your airline.";

/** "+35 min", "+1 h 30 min", "5 min early", "On time"; "not known yet" without a delay. */
export function delayText(minutes: number | null | undefined): string {
  if (minutes === null || minutes === undefined) return NOT_KNOWN;
  if (minutes === 0) return "On time";
  return minutes > 0 ? `+${formatMinutes(minutes)}` : `${formatMinutes(-minutes)} early`;
}

/** "Terminal 2 · Gate D11"; each missing one reads "not known yet". */
export function departureLine(snapshot: FlightStatus): string {
  const d = snapshot.departure;
  return `Terminal ${d.terminal ?? NOT_KNOWN} · Gate ${d.gate ?? NOT_KNOWN}`;
}

/** "Terminal A · Gate A22 · Belt A17", only what is known; null when nothing is. */
export function arrivalLine(snapshot: FlightStatus): string | null {
  const a = snapshot.arrival;
  const parts = [
    a.terminal ? `Terminal ${a.terminal}` : null,
    a.gate ? `Gate ${a.gate}` : null,
    a.baggage ? `Belt ${a.baggage}` : null,
  ].filter((p): p is string => p !== null);
  return parts.length ? parts.join(" · ") : null;
}

/** Why the provider cannot be used right now, in the words of the "which dependency is down"
 * pattern (Phase 9): it names aviationstack. */
export const PROBLEM_TEXT: Record<NonNullable<FlightStatusView["provider_problem"]>, string> = {
  not_set_up: "Flight status is not set up on this server.",
  stopped: "Flight status is not available right now: aviationstack refused this server's access.",
  quota: "Flight status is paused: aviationstack says its limit is reached.",
  paused: "Flight status is not available right now: aviationstack is not answering.",
};

/** ADR 036 decision 8: "Flight updates paused until 3 Jan: monthly limit reached". */
export function pausedText(until: string): string {
  return `Flight updates paused until ${formatDate(until, false)}: monthly limit reached.`;
}

/** The line under the status: where the values came from and when, "updated 14:32 · aviationstack".
 * A value past its scheduled check reads "last known 14:32" (decision 11). Null when the provider
 * was never asked. */
export function sourceLine(view: FlightStatusView): string | null {
  if (view.fetched_at === null) return null;
  const at = formatInstantClock(view.fetched_at);
  if (view.state === "not_yet_available") {
    return `${SOURCE_NAME} has no record of this flight yet · checked ${at}`;
  }
  return `${view.stale ? "last known" : "updated"} ${at} · ${SOURCE_NAME}`;
}

/** What a screen reader hears for the whole block (the refresh button is read on its own). */
export function statusSentence(view: FlightStatusView): string {
  const parts: string[] = [];
  const s = view.snapshot;
  if (s) {
    parts.push(`Flight status: ${STATUS_CHIP[s.status].label}.`);
    parts.push(`Departure ${departureLine(s)}.`);
    parts.push(`Delay: ${delayText(s.departure.delay_minutes)}.`);
    const arrival = arrivalLine(s);
    if (arrival) parts.push(`Arrival ${arrival}.`);
    if (s.status === "incident") parts.push(INCIDENT_NOTE);
  } else {
    parts.push(
      view.state === "not_yet_available"
        ? "Flight status not found yet."
        : "Flight status not known yet.",
    );
  }
  const source = sourceLine(view);
  if (source) parts.push(`${source.charAt(0).toUpperCase()}${source.slice(1)}.`);
  return parts.join(" ");
}

type Body = { reason?: unknown; budget_exhausted_until?: unknown };

const REFRESH_REFUSED: Record<string, string> = {
  too_early: "Refresh opens 6 hours before the flight leaves.",
  too_late: "Refresh closes 6 hours after the flight left.",
  no_departure: "Add the start time and the departure time zone to refresh this flight.",
};

/** What went wrong with a Refresh, in words. The server's own reason picks the sentence; anything
 * else falls back to the app's general wording (offline, too many requests, a server fault). */
export function describeRefreshError(error: unknown): string {
  if (error instanceof ApiError) {
    const body = (error.body ?? {}) as Body;
    const reason = typeof body.reason === "string" ? body.reason : null;
    if (error.code === "flight_budget_exhausted") {
      return typeof body.budget_exhausted_until === "string"
        ? pausedText(body.budget_exhausted_until)
        : "Flight updates are paused: monthly limit reached.";
    }
    if (error.code === "refresh_not_allowed" && reason && REFRESH_REFUSED[reason]) {
      return REFRESH_REFUSED[reason];
    }
    if (error.code === "flight_status_unavailable") {
      if (reason && reason in PROBLEM_TEXT) {
        return PROBLEM_TEXT[reason as keyof typeof PROBLEM_TEXT];
      }
      if (reason === "busy" || reason === "paced") {
        return "Flight status was just asked for. Try again in a minute.";
      }
      if (reason === "database") {
        return "Flight status is not available right now: the database is not answering.";
      }
      return "Flight status is not available right now: aviationstack did not answer.";
    }
    if (error.code === "flight_incomplete") {
      return "Add the airline code and the flight number to see its status.";
    }
  }
  return describeError(error);
}
