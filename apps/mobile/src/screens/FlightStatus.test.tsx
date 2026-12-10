import type { FlightStatusView, Itinerary } from "@detour/shared";
import { fireEvent, render, screen, waitFor } from "@testing-library/react-native";

import { AppContent } from "../App";
import { type CacheStore, createMemoryStore } from "../cache/store";
import { flightStatusKey } from "../data/flightStatus";
import { createFakeClient, offline } from "../testing/fakeClient";
import {
  ESSENTIALS_ID,
  TRIP_ID,
  makeFlight,
  makeFlightStatus,
  makeItinerary,
  makeTrip,
} from "../testing/fixtures";
import { Harness } from "../testing/harness";

jest.setTimeout(30_000);

// A flight's status in the day list (ADR 036, step 4): the chip, terminal, gate and delay, where
// the values came from, Refresh while the server allows it, and what is shown when the budget is
// spent or the provider is down. The server's answers are faked.

const GET = "GET /v1/trips/{trip_id}/flights/{item_id}/status";
const POST = "POST /v1/trips/{trip_id}/flights/{item_id}/status/refresh";
const ROUTE = {
  name: "itinerary",
  tripId: TRIP_ID,
  itineraryId: ESSENTIALS_ID,
  view: "days",
  day: 1,
} as const;

function planWithFlight(
  flight: Parameters<typeof makeFlight>[1] = {},
  edit: (plan: Itinerary) => void = () => {},
): Itinerary {
  const plan = makeItinerary("essentials");
  plan.days[0]!.items.push(makeFlight({ day_id: plan.days[0]!.id, position: 6 }, flight));
  edit(plan);
  return plan;
}

async function open(
  handlers: Record<string, unknown>,
  plan: Itinerary = planWithFlight(),
  options: { cache?: CacheStore; route?: Parameters<typeof Harness>[0]["initial"] } = {},
) {
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })],
    "GET /v1/itineraries/{itinerary_id}": () => plan,
    "GET /v1/attributions": () => [],
    ...handlers,
  } as never);
  await render(
    <Harness client={client} cache={options.cache} initial={options.route ?? ROUTE}>
      <AppContent />
    </Harness>,
  );
  await screen.findByTestId("leg-fl1");
  return client;
}

const refreshable = (over: Partial<FlightStatusView> = {}) =>
  makeFlightStatus({ refreshable: true, ...over });

test("the flight shows its status, terminal, gate, delay and where they came from", async () => {
  const client = await open({ [GET]: () => makeFlightStatus() });
  expect(await screen.findByText("Scheduled")).toBeOnTheScreen();
  expect(screen.getByText("+35 min")).toBeOnTheScreen();
  expect(screen.getByText("Terminal 2 · Gate D11")).toBeOnTheScreen();
  expect(screen.getByText("updated 14:32 · aviationstack")).toBeOnTheScreen();
  // Not refreshable: no button. The read asked the server for this leg of this trip, nothing else.
  expect(screen.queryByTestId("flight-status-refresh-fl1")).toBeNull();
  const reads = client.calls.filter((c) => c.method === "GET" && c.path.endsWith("/status"));
  expect(reads).toHaveLength(1);
  expect(reads[0]!.params).toMatchObject({ trip_id: TRIP_ID, item_id: "fl1" });
  expect(client.count(POST)).toBe(0);
});

test("what the provider left out reads 'not known yet'", async () => {
  await open({
    [GET]: () =>
      makeFlightStatus(
        {},
        { departure: { terminal: null, gate: null, delay_minutes: null }, status: "unknown" },
      ),
  });
  expect(await screen.findByText("Status unknown")).toBeOnTheScreen();
  expect(screen.getByText("Terminal not known yet · Gate not known yet")).toBeOnTheScreen();
  expect(screen.getByText("Delay not known yet")).toBeOnTheScreen();
});

test("a flight never asked about says so, and can be refreshed when the server allows", async () => {
  await open({
    [GET]: () => refreshable({ state: "not_fetched", snapshot: null, fetched_at: null }),
  });
  expect(await screen.findByText("Status not known yet")).toBeOnTheScreen();
  expect(screen.queryByText(/updated/)).toBeNull();
  expect(screen.getByTestId("flight-status-refresh-fl1")).toBeOnTheScreen();
});

test("a flight the provider does not have yet says when it was asked", async () => {
  await open({ [GET]: () => makeFlightStatus({}, null) });
  expect(await screen.findByText("Not found yet")).toBeOnTheScreen();
  expect(
    screen.getByText("aviationstack has no record of this flight yet · checked 14:32"),
  ).toBeOnTheScreen();
});

test("Refresh asks once, shows that it is working, and replaces what was shown", async () => {
  let finish: (view: FlightStatusView) => void = () => {};
  const answer = new Promise<FlightStatusView>((resolve) => (finish = resolve));
  const client = await open({
    [GET]: () => refreshable(),
    [POST]: () => answer,
  });
  await fireEvent.press(await screen.findByTestId("flight-status-refresh-fl1"));
  await waitFor(() => expect(screen.getByText("Refreshing…")).toBeOnTheScreen());
  // Pressing it again while it works does not ask again.
  await fireEvent.press(screen.getByTestId("flight-status-refresh-fl1"));
  finish(
    makeFlightStatus(
      {},
      { status: "active", departure: { terminal: "2", gate: "D14", delay_minutes: 50 } },
    ),
  );
  expect(await screen.findByText("Departed")).toBeOnTheScreen();
  expect(screen.getByText("+50 min")).toBeOnTheScreen();
  expect(screen.getByText("Terminal 2 · Gate D14")).toBeOnTheScreen();
  expect(screen.queryByTestId("flight-status-refresh-fl1")).toBeNull(); // fresh now
  expect(client.count(POST)).toBe(1);
  expect(client.calls.find((c) => c.method === "POST")!.params).toMatchObject({
    trip_id: TRIP_ID,
    item_id: "fl1",
  });
});

test("a spent budget shows the last status with the day updates resume, and no Refresh", async () => {
  await open({
    [GET]: () => makeFlightStatus({ budget_exhausted_until: "2027-01-03", refreshable: false }),
  });
  expect(await screen.findByText("Scheduled")).toBeOnTheScreen();
  expect(
    screen.getByText("Flight updates paused until Sun 3 Jan: monthly limit reached."),
  ).toBeOnTheScreen();
  expect(screen.queryByTestId("flight-status-refresh-fl1")).toBeNull();
});

test("a refresh that hits the spent budget says so and keeps what was shown", async () => {
  const client = await open({
    [GET]: () => refreshable(),
    [POST]: () => ({
      status: 409,
      body: {
        detail: "x",
        code: "flight_budget_exhausted",
        budget_exhausted_until: "2027-01-03",
      },
    }),
  });
  await fireEvent.press(await screen.findByTestId("flight-status-refresh-fl1"));
  expect(
    await screen.findByText("Flight updates paused until Sun 3 Jan: monthly limit reached."),
  ).toBeOnTheScreen();
  expect(screen.getByText("Terminal 2 · Gate D11")).toBeOnTheScreen();
  await waitFor(() => expect(client.count(GET)).toBe(2)); // read again, to show what the server now says
});

test("a provider that is down is named, and the last known status stays", async () => {
  await open({
    [GET]: () => makeFlightStatus({ provider_problem: "paused", stale: true, refreshable: false }),
  });
  expect(await screen.findByText("last known 14:32 · aviationstack")).toBeOnTheScreen();
  expect(screen.getByText("Terminal 2 · Gate D11")).toBeOnTheScreen();
  expect(
    screen.getByText("Flight status is not available right now: aviationstack is not answering."),
  ).toBeOnTheScreen();
  expect(screen.queryByTestId("flight-status-refresh-fl1")).toBeNull();
});

test("a refresh the provider cannot answer names the provider, and the read is repeated", async () => {
  let reads = 0;
  const client = await open({
    [GET]: () => (++reads === 1 ? refreshable() : makeFlightStatus({ provider_problem: "paused" })),
    [POST]: () => ({
      status: 503,
      body: { detail: "x", code: "flight_status_unavailable", reason: "timeout" },
    }),
  });
  await fireEvent.press(await screen.findByTestId("flight-status-refresh-fl1"));
  expect(
    await screen.findAllByText(
      "Flight status is not available right now: aviationstack did not answer.",
    ),
  ).toHaveLength(1);
  // The second read says the provider is paused; the Refresh button is gone with it.
  expect(
    await screen.findByText(
      "Flight status is not available right now: aviationstack is not answering.",
    ),
  ).toBeOnTheScreen();
  expect(screen.queryByTestId("flight-status-refresh-fl1")).toBeNull();
  expect(screen.getByText("Terminal 2 · Gate D11")).toBeOnTheScreen();
  expect(client.count(GET)).toBe(2);
});

test("without a key on the server, status is not set up", async () => {
  await open({
    [GET]: () =>
      makeFlightStatus(
        { provider_problem: "not_set_up", state: "not_fetched", fetched_at: null },
        null,
      ),
  });
  expect(await screen.findByText("Flight status is not set up on this server.")).toBeOnTheScreen();
});

test("with no connection and nothing saved, it says it is not available offline", async () => {
  await open({ [GET]: offline });
  expect(await screen.findByText("Flight status is not available offline.")).toBeOnTheScreen();
});

test("with no connection the saved status is shown, and cannot be refreshed", async () => {
  const cache = createMemoryStore();
  await cache.set(flightStatusKey(TRIP_ID, "fl1"), refreshable(), Date.now() - 3_600_000);
  await open({ [GET]: offline }, planWithFlight(), { cache });
  expect(await screen.findByText("Terminal 2 · Gate D11")).toBeOnTheScreen();
  expect(screen.getByText("updated 14:32 · aviationstack")).toBeOnTheScreen();
  expect(screen.queryByTestId("flight-status-refresh-fl1")).toBeNull();
});

test("a flight without its airline code and number has no status to ask for", async () => {
  const client = await open({ [GET]: () => makeFlightStatus() }, planWithFlight({ number: null }));
  expect(screen.queryByTestId("flight-status-fl1")).toBeNull();
  expect(client.count(GET)).toBe(0);
});

test("a flight on a day without a date has no status to ask for", async () => {
  const client = await open(
    { [GET]: () => makeFlightStatus() },
    planWithFlight({}, (plan) => {
      plan.days[0]!.date = null;
    }),
  );
  expect(screen.queryByTestId("flight-status-fl1")).toBeNull();
  expect(client.count(GET)).toBe(0);
});

test("the trip's Map tab shows the status under the day's flight", async () => {
  const overview = { name: "tripOverview", tripId: TRIP_ID, section: "map", day: 1 } as const;
  const active = await open({ [GET]: () => makeFlightStatus() }, planWithFlight(), {
    route: overview,
  });
  expect(await screen.findByText("Terminal 2 · Gate D11")).toBeOnTheScreen();
  expect(active.count(GET)).toBe(1);
});

test("a past trip's flights are not asked about", async () => {
  const client = createFakeClient({
    "GET /v1/trips": () => [
      makeTrip({ selected_itinerary_id: ESSENTIALS_ID, status: "past", archived_at: null }),
    ],
    "GET /v1/itineraries/{itinerary_id}": () => planWithFlight(),
    "GET /v1/attributions": () => [],
    [GET]: () => makeFlightStatus(),
  } as never);
  await render(
    <Harness
      client={client}
      initial={{ name: "tripOverview", tripId: TRIP_ID, section: "map", day: 1 }}
    >
      <AppContent />
    </Harness>,
  );
  await screen.findByTestId("leg-fl1");
  expect(screen.queryByTestId("flight-status-fl1")).toBeNull();
  expect(client.count(GET)).toBe(0);
});
