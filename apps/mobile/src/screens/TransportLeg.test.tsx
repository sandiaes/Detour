import type { Day, Itinerary } from "@detour/shared";
import { fireEvent, render, screen, waitFor } from "@testing-library/react-native";

import { AppContent } from "../App";
import { AddToTripSheet } from "../nav/BottomNav";
import { createFakeClient } from "../testing/fakeClient";
import {
  ESSENTIALS_ID,
  TRIP_ID,
  makeFlight,
  makeItinerary,
  makeLeg,
  makeTrip,
} from "../testing/fixtures";
import { Harness } from "../testing/harness";

jest.setTimeout(30_000);

// Transport legs the user enters by hand (ADR 032): adding one, a length left unknown, an
// arrival time instead of a length, a typed end, changing and removing one, and how the day list
// shows it. The server's answers are faked.

type Body = Record<string, unknown>;

function planWith(extra: (days: Day[]) => void = () => {}): Itinerary {
  const plan = makeItinerary("essentials", { status: "selected" });
  extra(plan.days);
  return plan;
}

async function showForm(
  route: { day?: number; itemId?: string } = {},
  plan: Itinerary = planWith(),
  handlers: Record<string, unknown> = {},
) {
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })],
    "GET /v1/itineraries/{itinerary_id}": () => plan,
    "GET /v1/trips/{trip_id}/stays": () => [],
    ...handlers,
  } as never);
  await render(
    <Harness
      client={client}
      initial={{ name: "transportLeg", tripId: TRIP_ID, itineraryId: ESSENTIALS_ID, ...route }}
    >
      <AppContent />
    </Harness>,
  );
  await screen.findByText("Add transport", {}, { timeout: 5000 }).catch(() => undefined);
  return client;
}

test("a train between two stops is added as the user entered it", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
      bodies.push(body);
      return makeLeg();
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-train"));
  await fireEvent.press(screen.getByTestId("leg-from"));
  await fireEvent.press(screen.getByText("Belvedere"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByText("St. Stephen's Cathedral"));
  // Belvedere ends at 12:51 and the next stop starts at 13:01: a 10 min train fits between.
  await fireEvent.changeText(screen.getByTestId("leg-start"), "12:51");
  await fireEvent.changeText(screen.getByTestId("leg-length"), "10");
  await fireEvent.changeText(screen.getByTestId("leg-note"), "Coach 7");
  expect(screen.getByTestId("leg-length-said")).toHaveTextContent("Length: 10 min");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    type: "transport",
    start_time: "12:51:00",
    duration_minutes: 10,
    position: 3,
    transport: {
      mode: "train",
      from_name: "Belvedere",
      to_name: "St. Stephen's Cathedral",
      is_journey: false,
      note: "Coach 7",
    },
  });
  expect((bodies[0]!.transport as Body).from_lat).toBe(48.1916);
});

test("a length left out is sent as unknown, and an end can be typed by hand", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
      bodies.push(body);
      return makeLeg();
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-from"));
  await fireEvent.press(screen.getByTestId("leg-from-type"));
  await fireEvent.changeText(screen.getByTestId("leg-from-name"), "Wien Hbf");
  await fireEvent.press(screen.getByTestId("leg-from-use"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByTestId("leg-to-type"));
  await fireEvent.changeText(screen.getByTestId("leg-to-name"), "Graz Hbf");
  await fireEvent.press(screen.getByTestId("leg-to-use"));
  expect(screen.getByTestId("leg-length-said")).toHaveTextContent(/time not entered/);
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    start_time: null,
    duration_minutes: null,
    transport: { from_name: "Wien Hbf", from_lat: null, to_name: "Graz Hbf", to_lat: null },
  });
});

test("an arrival time gives the length, and one before the start is the next day", async () => {
  await showForm({ day: 1 });
  await fireEvent.changeText(await screen.findByTestId("leg-start"), "22:30");
  await fireEvent.press(screen.getByTestId("leg-length-by-arrival"));
  await fireEvent.changeText(screen.getByTestId("leg-arrival"), "07:10");
  expect(screen.getByTestId("leg-length-said")).toHaveTextContent("Length: 8 h 40 min");
});

test("the save button waits for both ends", async () => {
  await showForm({ day: 1 });
  expect(await screen.findByTestId("leg-save")).toBeDisabled();
});

test("a leg is changed, and removed after a confirmation", async () => {
  const patches: Body[] = [];
  const deleted: string[] = [];
  const plan = planWith((days) => {
    // Between Belvedere (ends 12:51) and the next stop (13:01).
    days[0]!.items.splice(
      2,
      0,
      makeLeg({
        id: "leg1",
        day_id: days[0]!.id,
        start_time: "12:51:00",
        end_time: "13:01:00",
        duration_minutes: 10,
      }),
    );
  });
  await showForm({ itemId: "leg1" }, plan, {
    "PATCH /v1/items/{item_id}": ({ body }: { body: Body }) => {
      patches.push(body);
      return makeLeg();
    },
    "DELETE /v1/items/{item_id}": ({ params }: { params: { item_id: string } }) => {
      deleted.push(params.item_id);
      return undefined;
    },
  });
  expect(await screen.findByText("Change transport")).toBeTruthy();
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-bus"));
  await fireEvent.press(screen.getByTestId("leg-length-unknown"));
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toMatchObject({
    duration_minutes: null,
    start_time: "12:51:00",
    transport: { mode: "bus", from_name: "Rome", to_name: "Florence" },
  });
  expect(patches[0]).not.toHaveProperty("day_index");
  // Nothing that places it changed: it stays where it is.
  expect(patches[0]).not.toHaveProperty("position");
});

test("removing asks first", async () => {
  const deleted: string[] = [];
  const plan = planWith((days) => {
    days[0]!.items.splice(2, 0, makeLeg({ id: "leg1", day_id: days[0]!.id }));
  });
  await showForm({ itemId: "leg1" }, plan, {
    "DELETE /v1/items/{item_id}": ({ params }: { params: { item_id: string } }) => {
      deleted.push(params.item_id);
      return undefined;
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-remove"));
  expect(deleted).toEqual([]);
  await fireEvent.press(await screen.findByText("Yes, remove it"));
  await waitFor(() => expect(deleted).toEqual(["leg1"]));
});

test("the day list shows a leg with its mode, and a journey leg instead of the computed one", async () => {
  const plan = planWith((days) => {
    days[0]!.items.splice(2, 0, makeLeg({ id: "leg1", day_id: days[0]!.id }));
    const leg = makeLeg(
      { id: "j0", day_id: days[1]!.id, start_time: "08:00:00", end_time: "10:30:00" },
      { is_journey: true, from_name: "Vienna", to_name: "Graz", mode: "bus" },
    );
    days[1]!.items.unshift({ ...leg, duration_minutes: 150 });
    days[1]!.arrival = { ...days[1]!.arrival!, covered_by_item_id: "j0" };
  });
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })],
    "GET /v1/itineraries/{itinerary_id}": () => plan,
  } as never);
  await render(
    <Harness
      client={client}
      initial={{
        name: "itinerary",
        tripId: TRIP_ID,
        itineraryId: ESSENTIALS_ID,
        view: "days",
        day: 1,
      }}
    >
      <AppContent />
    </Harness>,
  );
  expect(await screen.findByTestId("leg-leg1")).toBeTruthy();
  expect(screen.getByText("Train · 1 h 30 min · 10:12 to 11:42")).toBeTruthy();
  expect(screen.getByLabelText(/^Train from Rome to Florence\./)).toBeTruthy();

  await fireEvent.press(screen.getByRole("tab", { name: "Day 2, Sun 2 May" }));
  expect(await screen.findByTestId("journey-2")).toBeTruthy();
  expect(screen.getByText("Bus from Vienna · 2 h 30 min · 08:00 to 10:30")).toBeTruthy();
  expect(screen.queryByTestId("arrival-2")).toBeNull();
});

test("the Add sheet offers Transport once the trip has a plan", async () => {
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })],
  } as never);
  await render(
    <Harness client={client} initial={{ name: "trips" }}>
      <AddToTripSheet tripId={TRIP_ID} onClose={() => {}} />
    </Harness>,
  );
  const row = await screen.findByTestId("add-sheet-transport");
  await waitFor(() => expect(row).not.toBeDisabled());
  expect(screen.getByText(/A train, bus or ferry you took or will take/)).toBeTruthy();
});

test("a ticket can be attached to a leg: Add document opens linked to it", async () => {
  const plan = planWith((days) => {
    days[0]!.items.splice(2, 0, makeLeg({ id: "leg1", day_id: days[0]!.id }));
  });
  await showForm({ itemId: "leg1" }, plan);
  await fireEvent.press(await screen.findByTestId("leg-document"));
  expect(await screen.findByRole("header", { name: "Add document" })).toBeOnTheScreen();
});

test("From lists cities first, then stays, then the day's stops, then Type a name", async () => {
  await showForm({ day: 1 }, planWith(), {
    "GET /v1/trips/{trip_id}/stays": () => [
      {
        id: "s1",
        trip_id: TRIP_ID,
        name: "Hotel Alpen",
        lat: 48.2,
        lon: 16.37,
        first_day: 1,
        last_day: 2,
        created_at: "2026-11-15T10:00:00Z",
      },
    ],
  });
  await fireEvent.press(await screen.findByTestId("leg-from"));
  const rows = screen
    .getAllByTestId(/^leg-from-(Cities|Where|Stops|type)/)
    .map((r) => r.props.testID as string);
  const group = (id: string) =>
    id.startsWith("leg-from-Cities")
      ? 0
      : id.startsWith("leg-from-Where")
        ? 1
        : id.startsWith("leg-from-Stops")
          ? 2
          : 3;
  const order = rows.map(group);
  expect(order).toEqual([...order].sort((a, b) => a - b));
  expect(new Set(order)).toEqual(new Set([0, 1, 2, 3]));
  expect(rows[rows.length - 1]).toBe("leg-from-type");
});

test("a leg from a stop goes right after it, and moving the later stops is asked first", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
      bodies.push(body);
      return makeLeg();
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-from"));
  await fireEvent.press(screen.getByText("Schönbrunn Palace"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByText("Belvedere"));
  await fireEvent.changeText(screen.getByTestId("leg-start"), "11:00");
  await fireEvent.changeText(screen.getByTestId("leg-length"), "45");
  await fireEvent.press(screen.getByTestId("leg-save"));
  expect(await screen.findByText("Move the later stops?")).toBeOnTheScreen();
  expect(bodies).toEqual([]);
  await fireEvent.press(screen.getByText("Move them 24 min later"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({ position: 2, shift_later_minutes: 24 });
});

test("without a clash a leg is saved at its place with no move", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
      bodies.push(body);
      return makeLeg();
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-from"));
  await fireEvent.press(screen.getByText("Schönbrunn Palace"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByText("Belvedere"));
  await fireEvent.changeText(screen.getByTestId("leg-start"), "11:00");
  await fireEvent.changeText(screen.getByTestId("leg-length"), "15");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({ position: 2 });
  expect(bodies[0]).not.toHaveProperty("shift_later_minutes");
});

test("a leg that leaves before the stop before it ends is not saved, and says why", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
      bodies.push(body);
      return makeLeg();
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-from"));
  await fireEvent.press(screen.getByText("Schönbrunn Palace"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByText("Belvedere"));
  await fireEvent.changeText(screen.getByTestId("leg-start"), "10:30");
  await fireEvent.changeText(screen.getByTestId("leg-length"), "20");
  await fireEvent.press(screen.getByTestId("leg-save"));
  expect(
    await screen.findByText(/It leaves before Schönbrunn Palace ends at 11:00/),
  ).toBeOnTheScreen();
  expect(bodies).toEqual([]);
});

// ---- flights (ADR 035) --------------------------------------------------------------------------

const suggest = (zone: string, name: string) => ({
  "GET /v1/timezones/suggest": () => ({ timezone: zone, city_name: name, distance_m: 120 }),
});

const post = (bodies: Body[]) => ({
  "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
    bodies.push(body);
    return makeFlight();
  },
});

async function pickFlight() {
  await fireEvent.press(await screen.findByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
}

test("a flight offers its fields, starts from the home airport and is saved with its zones", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    ...suggest("Europe/Vienna", "Vienna"),
    ...post(bodies),
  });
  expect(screen.queryByTestId("leg-carrier")).toBeNull(); // only for a flight
  await pickFlight();
  // Lisbon Humberto Delgado is the default airport (owner decision 2).
  expect(screen.getByTestId("leg-from-airport")).toHaveDisplayValue("LIS");
  expect(screen.getByTestId("leg-to-airport")).toHaveDisplayValue("");
  await fireEvent.changeText(screen.getByTestId("leg-carrier"), "tp");
  await fireEvent.changeText(screen.getByTestId("leg-number"), "1234");
  await fireEvent.changeText(screen.getByTestId("leg-to-airport"), "fco");
  expect(screen.getByTestId("leg-carrier")).toHaveDisplayValue("TP");
  expect(screen.getByTestId("leg-to-airport")).toHaveDisplayValue("FCO");
  // From: the home airport gives the departure zone, and says where it came from.
  expect(await screen.findByText("Proposed from your home airport, LIS")).toBeTruthy();
  await fireEvent.press(screen.getByTestId("leg-from"));
  await fireEvent.press(screen.getByTestId("leg-from-type"));
  await fireEvent.changeText(screen.getByTestId("leg-from-name"), "Lisbon");
  await fireEvent.press(screen.getByTestId("leg-from-use"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByTestId("leg-to-type"));
  await fireEvent.changeText(screen.getByTestId("leg-to-name"), "Rome");
  await fireEvent.press(screen.getByTestId("leg-to-use"));
  // No proposal for the arrival of a typed place: the user picks a zone from the list.
  expect(screen.getByTestId("leg-arr-zone")).toHaveTextContent(/Not set/);
  await fireEvent.press(screen.getByTestId("leg-arr-zone"));
  await fireEvent.press(screen.getByTestId("leg-arr-zone-search"));
  await fireEvent.changeText(screen.getByTestId("leg-arr-zone-query"), "rome");
  await fireEvent.press(screen.getByTestId("leg-arr-zone-Europe/Rome"));
  expect(screen.getByTestId("leg-arr-zone")).toHaveTextContent(/Europe\/Rome \(Rome time\)/);
  // The leg is entered by its arrival time: local at Rome. The server works the length out.
  await fireEvent.changeText(screen.getByTestId("leg-start"), "21:00");
  await fireEvent.changeText(screen.getByTestId("leg-arrival"), "23:50");
  expect(screen.getByTestId("leg-length-said")).toHaveTextContent(/worked out from the arrival/);
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({
    type: "transport",
    start_time: "21:00:00",
    transport: {
      mode: "flight",
      from_name: "Lisbon",
      to_name: "Rome",
      flight: {
        carrier: "TP",
        number: "1234",
        from_airport: "LIS",
        to_airport: "FCO",
        departure_tz: "Europe/Lisbon",
        arrival_tz: "Europe/Rome",
        arrival_time: "23:50:00",
      },
    },
  });
  expect(bodies[0]).not.toHaveProperty("duration_minutes"); // the server's to work out
});

test("a flight entered by its length sends the length and no arrival time", async () => {
  const bodies: Body[] = [];
  await showForm({ day: 1 }, planWith(), {
    ...suggest("Europe/Vienna", "Vienna"),
    ...post(bodies),
  });
  await pickFlight();
  await fireEvent.press(screen.getByTestId("leg-length-by-length"));
  await fireEvent.press(screen.getByTestId("leg-from"));
  await fireEvent.press(screen.getByTestId("leg-from-type"));
  await fireEvent.changeText(screen.getByTestId("leg-from-name"), "Lisbon");
  await fireEvent.press(screen.getByTestId("leg-from-use"));
  await fireEvent.press(screen.getByTestId("leg-to"));
  await fireEvent.press(screen.getByTestId("leg-to-type"));
  await fireEvent.changeText(screen.getByTestId("leg-to-name"), "Rome");
  await fireEvent.press(screen.getByTestId("leg-to-use"));
  await fireEvent.changeText(screen.getByTestId("leg-start"), "21:00");
  await fireEvent.changeText(screen.getByTestId("leg-length"), "170");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(bodies[0]).toMatchObject({ start_time: "21:00:00", duration_minutes: 170 });
  expect((bodies[0]!.transport as Body).flight).toMatchObject({
    from_airport: "LIS",
    departure_tz: "Europe/Lisbon", // the home airport, still the airport typed
    arrival_time: null,
  });
});

test("a zone near the place picked is proposed and says where it came from; Not set clears it", async () => {
  await showForm({ day: 1 }, planWith(), suggest("Europe/Vienna", "Vienna"));
  await pickFlight();
  await fireEvent.changeText(screen.getByTestId("leg-from-airport"), "VIE");
  await fireEvent.press(screen.getByTestId("leg-from"));
  await fireEvent.press(screen.getByText("Belvedere"));
  expect(await screen.findByText("Proposed from Belvedere, the place you picked")).toBeTruthy();
  expect(screen.getByTestId("leg-dep-zone")).toHaveTextContent(/Europe\/Vienna \(Vienna time\)/);
  await fireEvent.press(screen.getByTestId("leg-dep-zone"));
  await fireEvent.press(screen.getByTestId("leg-dep-zone-none"));
  expect(screen.getByTestId("leg-dep-zone")).toHaveTextContent(/Not set/);
  expect(screen.getAllByText(/Not set: the plan shows the flight without time zones/)).toHaveLength(
    2, // both ends: the arrival has nothing to propose from
  );
  expect(screen.queryByText(/Check it: it is saved/)).toBeNull();
});

test("an arrival time needs both zones, and says so", async () => {
  await showForm({ day: 1 }, planWith());
  await pickFlight();
  await fireEvent.changeText(screen.getByTestId("leg-start"), "21:00");
  await fireEvent.changeText(screen.getByTestId("leg-arrival"), "23:50");
  expect(await screen.findByText(/set both time zones first, or enter the length/)).toBeTruthy();
  expect(screen.getByTestId("leg-save")).toBeDisabled();
});

test("a wrong airport or airline code is named and blocks saving", async () => {
  await showForm({ day: 1 }, planWith());
  await pickFlight();
  await fireEvent.changeText(screen.getByTestId("leg-carrier"), "T");
  await fireEvent.changeText(screen.getByTestId("leg-to-airport"), "FC");
  expect(await screen.findByText("Problem: 2 letters or digits, like TP")).toBeTruthy();
  expect(screen.getByText("Problem: 3 letters, like FCO")).toBeTruthy();
});

test("on the trip's last day the home airport is the arrival, as a flight home", async () => {
  await showForm({ day: 2 }, planWith());
  await pickFlight();
  expect(screen.getByTestId("leg-to-airport")).toHaveDisplayValue("LIS");
  expect(screen.getByTestId("leg-from-airport")).toHaveDisplayValue("");
});

test("a saved flight is changed with its values, its zones and its arrival time", async () => {
  const patches: Body[] = [];
  const plan = planWith((days) => {
    days[0]!.items.push(makeFlight({ day_id: days[0]!.id, position: 6 }));
  });
  await showForm({ itemId: "fl1" }, plan, {
    "PATCH /v1/items/{item_id}": ({ body }: { body: Body }) => {
      patches.push(body);
      return makeFlight();
    },
  });
  expect(await screen.findByText("Change transport")).toBeTruthy();
  expect(screen.getByTestId("leg-carrier")).toHaveDisplayValue("TP");
  expect(screen.getByTestId("leg-number")).toHaveDisplayValue("1234");
  expect(screen.getByTestId("leg-from-airport")).toHaveDisplayValue("LIS");
  expect(screen.getByTestId("leg-arrival")).toHaveDisplayValue("23:50");
  expect(screen.getByTestId("leg-dep-zone")).toHaveTextContent(/Europe\/Lisbon/);
  expect(screen.getAllByText("Chosen by you")).toHaveLength(2);
  await fireEvent.changeText(screen.getByTestId("leg-number"), "1236");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toMatchObject({
    start_time: "21:00:00",
    transport: {
      mode: "flight",
      flight: {
        number: "1236",
        departure_tz: "Europe/Lisbon",
        arrival_tz: "Europe/Rome",
        arrival_time: "23:50:00",
      },
    },
  });
  expect(patches[0]).not.toHaveProperty("duration_minutes");
  expect(patches[0]).not.toHaveProperty("position"); // nothing that places it changed
});

test("changing a flight to another mode drops its flight values", async () => {
  const patches: Body[] = [];
  const plan = planWith((days) => {
    days[0]!.items.push(makeFlight({ day_id: days[0]!.id, position: 6 }));
  });
  await showForm({ itemId: "fl1" }, plan, {
    "PATCH /v1/items/{item_id}": ({ body }: { body: Body }) => {
      patches.push(body);
      return makeLeg();
    },
  });
  await fireEvent.press(await screen.findByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-train"));
  expect(screen.queryByTestId("leg-carrier")).toBeNull();
  await fireEvent.press(screen.getByTestId("leg-length-by-length"));
  await fireEvent.changeText(screen.getByTestId("leg-length"), "170");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect((patches[0]!.transport as Body).mode).toBe("train");
  expect(patches[0]!.transport as Body).not.toHaveProperty("flight");
});

test("the day list shows a flight as its number, airports and times in the arrival zone", async () => {
  const plan = planWith((days) => {
    days[0]!.items.push(makeFlight({ day_id: days[0]!.id, position: 6 }));
  });
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })],
    "GET /v1/itineraries/{itinerary_id}": () => plan,
  } as never);
  await render(
    <Harness
      client={client}
      initial={{
        name: "itinerary",
        tripId: TRIP_ID,
        itineraryId: ESSENTIALS_ID,
        view: "days",
        day: 1,
      }}
    >
      <AppContent />
    </Harness>,
  );
  expect(await screen.findByTestId("leg-fl1")).toBeTruthy();
  expect(screen.getByText("Flight TP 1234 · LIS → FCO · 21:00 to 23:50 Rome time")).toBeTruthy();
  expect(
    screen.getByLabelText(/^Flight TP 1234 from Lisbon \(LIS\) to Rome \(FCO\)\. 2 h 50 min\./),
  ).toBeTruthy();
});
