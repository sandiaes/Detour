import { ApiError, NetworkError } from "../api/unwrap";
import { makeFlightStatus } from "../testing/fixtures";
import {
  NOT_KNOWN,
  PROBLEM_TEXT,
  STATUS_CHIP,
  arrivalLine,
  delayText,
  departureLine,
  describeRefreshError,
  pausedText,
  sourceLine,
  statusSentence,
} from "./flightStatus";

test("every status word the provider has is a fixed word, and anything else is unknown", () => {
  expect(Object.keys(STATUS_CHIP).sort()).toEqual(
    ["active", "cancelled", "diverted", "incident", "landed", "scheduled", "unknown"].sort(),
  );
  expect(STATUS_CHIP.scheduled.label).toBe("Scheduled");
  expect(STATUS_CHIP.active.label).toBe("Departed");
  expect(STATUS_CHIP.landed.label).toBe("Landed");
  expect(STATUS_CHIP.cancelled).toEqual({ label: "Cancelled", tone: "danger" });
  expect(STATUS_CHIP.unknown.label).toBe("Status unknown");
});

test("the delay is written in minutes, and a missing one is not known", () => {
  expect(delayText(35)).toBe("+35 min");
  expect(delayText(90)).toBe("+1 h 30 min");
  expect(delayText(0)).toBe("On time");
  expect(delayText(-5)).toBe("5 min early");
  expect(delayText(null)).toBe(NOT_KNOWN);
  expect(delayText(undefined)).toBe(NOT_KNOWN);
});

test("terminal and gate, each 'not known yet' when the provider left it out", () => {
  const known = makeFlightStatus().snapshot!;
  expect(departureLine(known)).toBe("Terminal 2 · Gate D11");
  const none = makeFlightStatus({}, { departure: { terminal: null, gate: null } }).snapshot!;
  expect(departureLine(none)).toBe("Terminal not known yet · Gate not known yet");
  const gateOnly = makeFlightStatus({}, { departure: { gate: "B4" } }).snapshot!;
  expect(departureLine(gateOnly)).toBe("Terminal not known yet · Gate B4");
});

test("the arrival line holds only what is known", () => {
  expect(arrivalLine(makeFlightStatus().snapshot!)).toBeNull();
  const landed = makeFlightStatus(
    {},
    { status: "landed", arrival: { terminal: "A", gate: "A22", baggage: "A17" } },
  ).snapshot!;
  expect(arrivalLine(landed)).toBe("Terminal A · Gate A22 · Belt A17");
  const belt = makeFlightStatus({}, { arrival: { baggage: "7" } }).snapshot!;
  expect(arrivalLine(belt)).toBe("Belt 7");
});

test("where a value came from and when, on the phone's own clock", () => {
  expect(sourceLine(makeFlightStatus())).toBe("updated 14:32 · aviationstack");
  expect(sourceLine(makeFlightStatus({ stale: true }))).toBe("last known 14:32 · aviationstack");
  expect(sourceLine(makeFlightStatus({}, null))).toBe(
    "aviationstack has no record of this flight yet · checked 14:32",
  );
  expect(
    sourceLine(makeFlightStatus({ state: "not_fetched", snapshot: null, fetched_at: null })),
  ).toBe(null);
});

test("the sentence a screen reader hears says the same as the screen", () => {
  expect(statusSentence(makeFlightStatus())).toBe(
    "Flight status: Scheduled. Departure Terminal 2 · Gate D11. Delay: +35 min. Updated 14:32 · aviationstack.",
  );
  expect(
    statusSentence(makeFlightStatus({ state: "not_fetched", snapshot: null, fetched_at: null })),
  ).toBe("Flight status not known yet.");
  expect(statusSentence(makeFlightStatus({}, { status: "incident" }))).toContain(
    "The provider reports an incident: check with your airline.",
  );
});

test("a pause names the day it ends, as the plan says", () => {
  expect(pausedText("2027-01-03")).toBe(
    "Flight updates paused until Sun 3 Jan: monthly limit reached.",
  );
});

test("each way the provider can be down is named, and each is aviationstack's", () => {
  expect(PROBLEM_TEXT.paused).toMatch(/aviationstack is not answering/);
  expect(PROBLEM_TEXT.stopped).toMatch(/aviationstack refused/);
  expect(PROBLEM_TEXT.quota).toMatch(/aviationstack says its limit/);
  expect(PROBLEM_TEXT.not_set_up).toMatch(/not set up/);
});

function refused(status: number, code: string, body: Record<string, unknown> = {}) {
  return new ApiError(status, code, "x", { detail: "x", code, ...body });
}

test("a refresh that failed says why, by the server's own reason", () => {
  expect(
    describeRefreshError(refused(503, "flight_status_unavailable", { reason: "paused" })),
  ).toBe(PROBLEM_TEXT.paused);
  expect(describeRefreshError(refused(503, "flight_status_unavailable", { reason: "quota" }))).toBe(
    PROBLEM_TEXT.quota,
  );
  expect(
    describeRefreshError(refused(503, "flight_status_unavailable", { reason: "busy" })),
  ).toMatch(/try again in a minute/i);
  expect(
    describeRefreshError(refused(503, "flight_status_unavailable", { reason: "timeout" })),
  ).toBe("Flight status is not available right now: aviationstack did not answer.");
  expect(
    describeRefreshError(
      refused(409, "flight_budget_exhausted", { budget_exhausted_until: "2027-01-03" }),
    ),
  ).toBe("Flight updates paused until Sun 3 Jan: monthly limit reached.");
  expect(describeRefreshError(refused(409, "refresh_not_allowed", { reason: "too_early" }))).toBe(
    "Refresh opens 6 hours before the flight leaves.",
  );
  expect(
    describeRefreshError(refused(409, "refresh_not_allowed", { reason: "no_departure" })),
  ).toMatch(/start time/);
});

test("a refresh with no connection says so in the app's usual words", () => {
  expect(describeRefreshError(new NetworkError())).toMatch(/could not be reached/);
});
