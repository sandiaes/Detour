import type { Itinerary, Trip } from "@detour/shared";
import { act, render, screen, waitFor } from "@testing-library/react-native";
import { useEffect } from "react";
import { AppState } from "react-native";

import { keys } from "../data/actions";
import { useData } from "../data/DataProvider";
import { DEFAULT_REMINDER_HOURS } from "../domain/checkins";
import { type Navigation, useNavigation } from "../nav/Navigator";
import { createFakeClient } from "../testing/fakeClient";
import { type FakeNotifier, createFakeNotifier } from "../testing/fakeNotifier";
import { ESSENTIALS_ID, TRIP_ID, makeFlight, makeItinerary, makeTrip } from "../testing/fixtures";
import { Harness } from "../testing/harness";
import { createMemoryReminderStore } from "./store";

// The check-in reminder keeps in step with the plans (ADR 035 decision 9), tested with a fake
// phone whose clock the test moves: it fires on time, is cancelled when the leg is removed or the
// trip is gone, and is moved when the time changes. No native module is reached.

const HOUR = 3_600_000;
// makeFlight leaves Lisbon at 21:00 on 2027-05-01, which is 20:00 UTC; the reminder is 48 h before.
const DEPARTURE = Date.UTC(2027, 4, 1, 20, 0, 0);
const FIRES = DEPARTURE - DEFAULT_REMINDER_HOURS * HOUR;

type Server = { trips: Trip[]; plan: Itinerary };

function serverWith(...flights: ReturnType<typeof makeFlight>[]): Server {
  const plan = makeItinerary("essentials", { status: "selected" });
  plan.days[0]!.items.push(...flights);
  return { trips: [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })], plan };
}

type Probed = { data: ReturnType<typeof useData>; nav: Navigation };
const held: { current: Probed | null } = { current: null };
/** What a screen can reach: the app's data and its navigation, for the test to act on. */
const probe = () => held.current as Probed;
function Probe() {
  const data = useData();
  const nav = useNavigation();
  useEffect(() => {
    held.current = { data, nav };
  });
  return null;
}

async function start(
  server: Server,
  notifier: FakeNotifier = createFakeNotifier(),
  options: { reminders?: ReturnType<typeof createMemoryReminderStore>; offline?: boolean } = {},
) {
  const client = createFakeClient({
    "GET /v1/trips": () => server.trips,
    "GET /v1/itineraries/{itinerary_id}": () => server.plan,
  } as never);
  await render(
    <Harness
      client={client}
      notifier={notifier}
      now={notifier.now}
      {...(options.reminders ? { reminders: options.reminders } : {})}
    >
      <Probe />
    </Harness>,
  );
  await waitFor(() => expect(client.count("GET /v1/trips")).toBeGreaterThan(0));
  return client;
}

/** The server changed: forget what the app holds, as an edit's screen does, and let it read again. */
async function serverChanged(prefix: string) {
  await act(async () => {
    probe().data.invalidate(prefix);
  });
}

afterEach(() => {
  held.current = null;
  jest.restoreAllMocks();
});

test("a reminder is scheduled for 48 h before departure and fires on time, once", async () => {
  const notifier = createFakeNotifier();
  await start(serverWith(makeFlight()), notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));
  const [scheduled] = await notifier.scheduled();
  expect(scheduled).toMatchObject({ id: "checkin:fl1", fireAt: FIRES, tripId: TRIP_ID, day: 1 });

  notifier.advanceTo(FIRES - 1);
  expect(notifier.fired).toEqual([]);
  notifier.advanceTo(FIRES);
  expect(notifier.fired).toHaveLength(1);
  expect(notifier.fired[0]).toMatchObject({
    title: "Check-in reminder",
    body: "Check in for TP 1234 to Rome: departs 21:00 Lisbon time, Sat 1 May",
  });
  notifier.advanceTo(DEPARTURE);
  expect(notifier.fired).toHaveLength(1);
});

test("reading the same plan again schedules nothing twice", async () => {
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  await start(server, notifier);
  await waitFor(() => expect(notifier.log).toEqual(["schedule checkin:fl1"]));
  await serverChanged(keys.itinerary(ESSENTIALS_ID));
  await serverChanged(keys.trips);
  await act(async () => {
    await new Promise((r) => setTimeout(r, 20));
  });
  expect(notifier.log).toEqual(["schedule checkin:fl1"]);
});

test("the reminder is cancelled when the leg is removed", async () => {
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  await start(server, notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));

  server.plan = serverWith().plan; // the leg is deleted
  await serverChanged(keys.itinerary(ESSENTIALS_ID));
  await waitFor(async () => expect(await notifier.scheduled()).toEqual([]));
  expect(notifier.log).toContain("cancel checkin:fl1");

  notifier.advanceTo(DEPARTURE);
  expect(notifier.fired).toEqual([]);
});

test("the reminder moves when the flight's time changes", async () => {
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  await start(server, notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));

  // The flight now leaves 3 h later (Lisbon 00:00 the next day = 23:00 UTC).
  server.plan = serverWith(
    makeFlight({ start_time: "00:00:00" }, { departure_at: "2027-05-01T23:00:00Z" }),
  ).plan;
  await serverChanged(keys.itinerary(ESSENTIALS_ID));
  const movedTo = FIRES + 3 * HOUR;
  await waitFor(async () => expect((await notifier.scheduled())[0]?.fireAt).toBe(movedTo));

  notifier.advanceTo(FIRES + 1);
  expect(notifier.fired).toEqual([]); // nothing at the old time
  notifier.advanceTo(movedTo);
  expect(notifier.fired).toHaveLength(1);
  expect(notifier.fired[0]?.body).toContain("departs 00:00 Lisbon time");
});

test("a deleted trip takes its reminder with it, and so does a trip that becomes past", async () => {
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  await start(server, notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));

  server.trips = [];
  await serverChanged(keys.trips);
  await waitFor(async () => expect(await notifier.scheduled()).toEqual([]));

  server.trips = [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })];
  await serverChanged(keys.trips);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));
  server.trips = [makeTrip({ selected_itinerary_id: ESSENTIALS_ID, status: "past" })];
  await serverChanged(keys.trips);
  await waitFor(async () => expect(await notifier.scheduled()).toEqual([]));
});

test("a reminder turned off on this phone, or with its own hours, follows the setting", async () => {
  const notifier = createFakeNotifier();
  const reminders = createMemoryReminderStore([{ itemId: "fl1", tripId: TRIP_ID, hours: 24 }]);
  await start(serverWith(makeFlight()), notifier, { reminders });
  await waitFor(async () =>
    expect((await notifier.scheduled())[0]?.fireAt).toBe(DEPARTURE - 24 * HOUR),
  );

  await reminders.put({ itemId: "fl1", tripId: TRIP_ID, hours: null });
  await serverChanged(keys.trips);
  await waitFor(async () => expect(await notifier.scheduled()).toEqual([]));
});

test("a shared trip changed by the partner is picked up when the app comes back to the front", async () => {
  let listener: ((state: string) => void) | null = null;
  jest.spyOn(AppState, "addEventListener").mockImplementation(((_: string, fn: never) => {
    listener = fn;
    return { remove: () => undefined };
  }) as never);
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  const client = await start(server, notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));

  // The partner moved the flight; this phone still holds a fresh copy of the old plan.
  server.plan = serverWith(makeFlight({}, { departure_at: "2027-05-02T20:00:00Z" })).plan;
  const before = client.count("GET /v1/itineraries/{itinerary_id}");
  await act(async () => {
    listener!("active");
  });
  await waitFor(async () =>
    expect((await notifier.scheduled())[0]?.fireAt).toBe(FIRES + 24 * HOUR),
  );
  expect(client.count("GET /v1/itineraries/{itinerary_id}")).toBeGreaterThan(before);
});

test("offline, the plan kept on the phone is used, and a trip it cannot read keeps its reminder", async () => {
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  const client = await start(server, notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));

  // The connection drops and the app forgets its in-memory copies. The copy kept on the phone is a
  // later read of a plan whose flight leaves a day later: it is what the reminder follows.
  const later = serverWith(makeFlight({}, { departure_at: "2027-05-02T20:00:00Z" })).plan;
  await probe().data.cache.set(keys.itinerary(ESSENTIALS_ID), later);
  const failing = createFakeClient({
    "GET /v1/trips": () => {
      throw new TypeError("Network request failed");
    },
    "GET /v1/itineraries/{itinerary_id}": () => {
      throw new TypeError("Network request failed");
    },
  } as never);
  Object.assign(client, { GET: failing.GET });
  await serverChanged("");
  await waitFor(async () =>
    expect((await notifier.scheduled())[0]?.fireAt).toBe(FIRES + 24 * HOUR),
  );

  // With no copy of the plan at all the reminder is left as it was, not cancelled.
  await probe().data.cache.remove(keys.itinerary(ESSENTIALS_ID));
  await serverChanged(keys.itinerary(ESSENTIALS_ID));
  await act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });
  expect(await notifier.scheduled()).toHaveLength(1);
  expect(notifier.log.filter((l) => l.startsWith("cancel"))).toEqual(["cancel checkin:fl1"]); // only the move
});

test("without the permission nothing is scheduled; once it is allowed the reminder appears", async () => {
  const notifier = createFakeNotifier({ permission: "undetermined" });
  await start(serverWith(makeFlight()), notifier);
  await act(async () => {
    await new Promise((r) => setTimeout(r, 30));
  });
  expect(await notifier.scheduled()).toEqual([]);
  expect(notifier.asked()).toBe(0); // the app never asks on its own at start

  notifier.setPermission({ status: "granted", canAskAgain: true });
  await serverChanged(keys.trips);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));
});

test("a tap on a reminder opens the trip on that day, once", async () => {
  const notifier = createFakeNotifier();
  await start(serverWith(makeFlight()), notifier);
  await waitFor(async () => expect(await notifier.scheduled()).toHaveLength(1));
  const [reminder] = await notifier.scheduled();
  notifier.advanceTo(FIRES);

  await act(async () => {
    notifier.tap(reminder!);
  });
  expect(probe().nav.route).toEqual({
    name: "tripOverview",
    tripId: TRIP_ID,
    day: 1,
    itemId: "fl1",
  });
  expect(probe().nav.depth).toBe(2);
  // Back goes to Trips, not out of the app.
  await act(async () => {
    probe().nav.back();
  });
  expect(probe().nav.route.name).toBe("trips");
});

test("the app opened by a reminder lands on the trip's day", async () => {
  const notifier = createFakeNotifier();
  const server = serverWith(makeFlight());
  const reminder = {
    id: "checkin:fl1",
    fireAt: FIRES,
    title: "Check-in reminder",
    body: "x",
    tripId: TRIP_ID,
    itineraryId: ESSENTIALS_ID,
    itemId: "fl1",
    day: 2,
  };
  notifier.openWith(reminder);
  await start(server, notifier);
  await waitFor(() =>
    expect(probe().nav.route).toEqual({
      name: "tripOverview",
      tripId: TRIP_ID,
      day: 2,
      itemId: "fl1",
    }),
  );
  expect(screen).toBeTruthy();
});
