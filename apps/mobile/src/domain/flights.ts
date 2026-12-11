import type { FlightInfo } from "@detour/shared";

import { zoneCity } from "./timeZones";

// Flights (ADR 035): what the user types about a flight, checked for its format only (nothing is
// looked up, so an airline or an airport may not exist), and where a time zone is proposed from.
// The phone does no time-zone arithmetic: instants, the arrival clock and its date come from the
// server (`FlightInfo.departure_at`, `arrival_time`, `arrival_date`).

/** The default airport of the owner's phone (ADR 035 decision 4a, owner decision 2): entered here
 * once, not looked up. It prefills a new flight's From (or To, on the trip's last day) and gives
 * that airport its time zone. A setting to change it is not built yet. */
export const HOME_AIRPORT = {
  code: "LIS",
  name: "Lisbon Humberto Delgado",
  timeZone: "Europe/Lisbon",
} as const;

/** The longest flight number: up to 4 digits and a letter. */
export const FLIGHT_NUMBER_MAX = 5;

const CARRIER = /^[A-Z0-9]{2}$/;
const NUMBER = /^[0-9]{1,4}[A-Z]?$/;
const AIRPORT = /^[A-Z]{3}$/;

/** Upper case, no spaces: what an airline or airport code is typed as. */
export const cleanCode = (text: string, max: number) =>
  text
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, max);

export type FlightFields = {
  carrier: string;
  number: string;
  fromAirport: string;
  toAirport: string;
};

/** What is wrong with the typed values, field by field; an empty field is fine (every one is
 * optional). A flight number needs its airline code, as the server checks. */
export function flightProblems(f: FlightFields): Partial<Record<keyof FlightFields, string>> {
  const out: Partial<Record<keyof FlightFields, string>> = {};
  if (f.carrier && !CARRIER.test(f.carrier)) out.carrier = "2 letters or digits, like TP";
  if (f.number && !NUMBER.test(f.number)) out.number = "1 to 4 digits, then maybe a letter";
  if (f.number && !f.carrier) out.carrier = "Add the airline code for this number";
  if (f.fromAirport && !AIRPORT.test(f.fromAirport)) out.fromAirport = "3 letters, like LIS";
  if (f.toAirport && !AIRPORT.test(f.toAirport)) out.toAirport = "3 letters, like FCO";
  return out;
}

/** "TP 1234", or null without both parts. */
export function flightLabel(f: Pick<FlightInfo, "carrier" | "number"> | null | undefined) {
  return f?.carrier && f.number ? `${f.carrier} ${f.number}` : null;
}

/** "LIS → FCO"; one end known reads "from LIS" or "to FCO"; null without either. */
export function airportsLine(
  f: Pick<FlightInfo, "from_airport" | "to_airport"> | null | undefined,
) {
  if (!f) return null;
  if (f.from_airport && f.to_airport) return `${f.from_airport} → ${f.to_airport}`;
  if (f.from_airport) return `from ${f.from_airport}`;
  if (f.to_airport) return `to ${f.to_airport}`;
  return null;
}

/** Where a proposed zone came from, in the words the form shows beside it (decision 4). */
export type ZoneSource =
  { kind: "home"; code: string } | { kind: "point"; name: string } | { kind: "city"; name: string };

export type ZoneProposal = { zone: string; source: ZoneSource };

export function sourceText(source: ZoneSource): string {
  switch (source.kind) {
    case "home":
      return `from your home airport, ${source.code}`;
    case "point":
      return `from ${source.name}, the place you picked`;
    case "city":
      return `from ${source.name}, your city that day`;
  }
}

export type ProposalInputs = {
  /** The airport code typed for this end. */
  airport: string;
  /** The zone the server found near this end's point (a stop, city or stay picked from the trip). */
  pointZone: { zone: string; name: string } | null;
  /** The zone the server found near the trip's city on that day. */
  cityZone: { zone: string; name: string } | null;
};

/** The zone to propose for one end of a flight, in the order of ADR 035 decision 4: the home
 * airport's own zone, then the zone near the point picked for that end, then the trip's city that
 * day. Null when none applies: the user then picks one. Nothing is stored until the user has seen
 * and saved it. */
export function proposeZone(inputs: ProposalInputs): ZoneProposal | null {
  if (inputs.airport === HOME_AIRPORT.code) {
    return { zone: HOME_AIRPORT.timeZone, source: { kind: "home", code: HOME_AIRPORT.code } };
  }
  if (inputs.pointZone) {
    return {
      zone: inputs.pointZone.zone,
      source: { kind: "point", name: inputs.pointZone.name },
    };
  }
  if (inputs.cityZone) {
    return { zone: inputs.cityZone.zone, source: { kind: "city", name: inputs.cityZone.name } };
  }
  return null;
}

/** "Rome time" for a zone; null without one. */
export const zoneTimeName = (zone: string | null | undefined) =>
  zone ? `${zoneCity(zone)} time` : null;

// -- who is on a flight (ADR 037, owner decision 1) -----------------------------------------------

/** Who is ticked: the flight's own list, or every member while it has none (the default). */
export function ticked(allMembers: string[], travellers: string[] | null | undefined): Set<string> {
  return new Set(travellers ?? allMembers);
}

/**
 * The list to save after ticking or unticking one person. Everyone ticked is saved as no list
 * (null), so a member who joins the trip later is on the flight too; at least one person stays
 * ticked (a flight nobody is on has nobody to alert).
 */
export function toggleTraveller(
  allMembers: string[],
  travellers: string[] | null | undefined,
  personId: string,
): string[] | null {
  const on = ticked(allMembers, travellers);
  if (on.has(personId)) {
    if (on.size === 1) return travellers ?? null; // the last one stays
    on.delete(personId);
  } else {
    on.add(personId);
  }
  const next = allMembers.filter((m) => on.has(m));
  return next.length === allMembers.length ? null : next;
}
