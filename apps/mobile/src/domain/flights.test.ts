import {
  HOME_AIRPORT,
  airportsLine,
  cleanCode,
  flightLabel,
  flightProblems,
  proposeZone,
  sourceText,
  zoneTimeName,
} from "./flights";
import { TIME_ZONES, isListedZone, searchTimeZones, zoneCity } from "./timeZones";

// Flights (ADR 035): what is typed is checked for its format only, and a time zone is proposed in
// a fixed order and never filled in unseen.

test("the home airport is Lisbon Humberto Delgado, as the owner decided", () => {
  expect(HOME_AIRPORT).toEqual({
    code: "LIS",
    name: "Lisbon Humberto Delgado",
    timeZone: "Europe/Lisbon",
  });
  expect(isListedZone(HOME_AIRPORT.timeZone)).toBe(true);
});

test("codes are typed in capitals with no spaces or symbols, up to their length", () => {
  expect(cleanCode(" tp-1 ", 2)).toBe("TP");
  expect(cleanCode("86a", 5)).toBe("86A");
  expect(cleanCode("lisbon", 3)).toBe("LIS");
});

test("the format rules are the server's, and an empty field is fine", () => {
  const ok = { carrier: "TP", number: "1234", fromAirport: "LIS", toAirport: "FCO" };
  expect(flightProblems(ok)).toEqual({});
  expect(flightProblems({ carrier: "", number: "", fromAirport: "", toAirport: "" })).toEqual({});
  expect(flightProblems({ ...ok, number: "86A" })).toEqual({});
  expect(flightProblems({ ...ok, carrier: "T" }).carrier).toMatch(/2 letters or digits/);
  expect(flightProblems({ ...ok, number: "12345" }).number).toMatch(/1 to 4 digits/);
  expect(flightProblems({ ...ok, number: "A12" }).number).toBeTruthy();
  expect(flightProblems({ ...ok, fromAirport: "LI" }).fromAirport).toMatch(/3 letters/);
  expect(flightProblems({ ...ok, toAirport: "F0O" }).toAirport).toMatch(/3 letters/);
  // A number needs its airline.
  expect(flightProblems({ ...ok, carrier: "" }).carrier).toMatch(/airline code/);
});

test("labels are written from what is there, never filled in", () => {
  expect(flightLabel({ carrier: "TP", number: "1234" })).toBe("TP 1234");
  expect(flightLabel({ carrier: "TP", number: null })).toBeNull();
  expect(flightLabel(null)).toBeNull();
  expect(airportsLine({ from_airport: "LIS", to_airport: "FCO" })).toBe("LIS → FCO");
  expect(airportsLine({ from_airport: "LIS", to_airport: null })).toBe("from LIS");
  expect(airportsLine({ from_airport: null, to_airport: "FCO" })).toBe("to FCO");
  expect(airportsLine({ from_airport: null, to_airport: null })).toBeNull();
  expect(zoneTimeName("Europe/Rome")).toBe("Rome time");
  expect(zoneTimeName("America/New_York")).toBe("New York time");
  expect(zoneTimeName(null)).toBeNull();
});

test("a zone is proposed from the home airport, then the point picked, then the city that day", () => {
  const point = { zone: "Europe/Rome", name: "Rome" };
  const city = { zone: "Europe/Vienna", name: "Vienna" };
  expect(proposeZone({ airport: "LIS", pointZone: point, cityZone: city })).toEqual({
    zone: "Europe/Lisbon",
    source: { kind: "home", code: "LIS" },
  });
  expect(proposeZone({ airport: "FCO", pointZone: point, cityZone: city })).toEqual({
    zone: "Europe/Rome",
    source: { kind: "point", name: "Rome" },
  });
  expect(proposeZone({ airport: "", pointZone: null, cityZone: city })).toEqual({
    zone: "Europe/Vienna",
    source: { kind: "city", name: "Vienna" },
  });
  // Nothing to go on: no zone is guessed from an airport code.
  expect(proposeZone({ airport: "FCO", pointZone: null, cityZone: null })).toBeNull();
});

test("the source of a proposal is said in words", () => {
  expect(sourceText({ kind: "home", code: "LIS" })).toBe("from your home airport, LIS");
  expect(sourceText({ kind: "point", name: "Rome" })).toBe("from Rome, the place you picked");
  expect(sourceText({ kind: "city", name: "Vienna" })).toBe("from Vienna, your city that day");
});

test("the time zone list is searched by city, and every name has a city", () => {
  expect(searchTimeZones("")).toEqual([]);
  expect(searchTimeZones("rome")).toEqual(["Europe/Rome"]);
  expect(searchTimeZones("new york")[0]).toBe("America/New_York");
  expect(searchTimeZones("york")[0]).toBe("America/New_York");
  expect(searchTimeZones("europe/lis")).toContain("Europe/Lisbon");
  expect(searchTimeZones("zzzz")).toEqual([]);
  expect(searchTimeZones("a", 5)).toHaveLength(5);
  expect(zoneCity("America/Argentina/Buenos_Aires")).toBe("Buenos Aires");
  expect(zoneCity("UTC")).toBe("UTC");
  expect(TIME_ZONES).toContain("Europe/Vienna");
  expect(new Set(TIME_ZONES).size).toBe(TIME_ZONES.length);
});
