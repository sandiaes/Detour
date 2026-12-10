import { fireEvent, render, screen, waitFor } from "@testing-library/react-native";

import { AppContent } from "../App";
import { ticked, toggleTraveller } from "../domain/flights";
import { createFakeClient } from "../testing/fakeClient";
import { ESSENTIALS_ID, TRIP_ID, makeFlight, makeItinerary, makeTrip } from "../testing/fixtures";
import { Harness } from "../testing/harness";

jest.setTimeout(30_000);

// "Who's on this flight" (ADR 037 owner decision 1): flight alerts go to the people ticked.

const ME = "11111111-2222-3333-4444-555555555555";
const ANA = "22222222-2222-3333-4444-555555555555";
const BEN = "33333333-2222-3333-4444-555555555555";
const OWNER = { person_id: ME, name: "Jose", role: "owner", you: true };
const ANA_EDITOR = { person_id: ANA, name: "Ana", role: "editor", you: false };

test("ticking: everyone is on by default, and saving everyone saves no list", () => {
  const all = [ME, ANA, BEN];
  expect([...ticked(all, null)]).toEqual(all);
  expect(toggleTraveller(all, null, ANA)).toEqual([ME, BEN]);
  expect(toggleTraveller(all, [ME, BEN], ANA)).toBeNull();
  expect(toggleTraveller(all, [ME, BEN], BEN)).toEqual([ME]);
  // The last person stays ticked.
  expect(toggleTraveller(all, [ME], ME)).toEqual([ME]);
  expect(toggleTraveller([ME, ANA], null, ME)).toEqual([ANA]);
});

type Body = Record<string, unknown>;

async function show(members: unknown[], withFlight: boolean) {
  const plan = makeItinerary("essentials", { status: "selected" });
  if (withFlight) {
    plan.days[0]!.items.push(makeFlight({ day_id: plan.days[0]!.id, position: 6, id: "fl1" }));
  }
  const bodies: Body[] = [];
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID, members } as never)],
    "GET /v1/itineraries/{itinerary_id}": () => plan,
    "GET /v1/trips/{trip_id}/stays": () => [],
    "GET /v1/timezones/suggest": () => ({ timezone: "Europe/Vienna", city_name: "Vienna" }),
    "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
      bodies.push(body);
      return makeFlight({ id: "fl2" });
    },
  } as never);
  await render(
    <Harness
      client={client}
      initial={{
        name: "transportLeg",
        tripId: TRIP_ID,
        itineraryId: ESSENTIALS_ID,
      }}
    >
      <AppContent />
    </Harness>,
  );
  await screen.findByTestId("leg-mode", {}, { timeout: 5000 });
  return bodies;
}

async function fillNewFlight() {
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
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
}

test("a trip of one person has no picker", async () => {
  await show([OWNER], false);
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
  expect(screen.queryByText("Who's on this flight")).toBeNull();
});

test("a shared trip ticks everyone, and a flight saved untouched has no list", async () => {
  const bodies = await show([OWNER, ANA_EDITOR], false);
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
  expect(screen.getByText("Who's on this flight")).toBeOnTheScreen();
  expect(screen.getByLabelText("Ana: on this flight")).toBeOnTheScreen();
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect((bodies[0] as { transport: { flight: Body } }).transport.flight).not.toHaveProperty(
    "travellers",
  );
});

test("unticking the partner saves the list of the people left; the last one stays", async () => {
  const bodies = await show([OWNER, ANA_EDITOR], false);
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
  await fireEvent.press(screen.getByTestId(`leg-traveller-${ANA}`));
  expect(screen.getByLabelText("Ana: not on this flight")).toBeOnTheScreen();
  // Unticking the only person left does nothing.
  await fireEvent.press(screen.getByTestId(`leg-traveller-${ME}`));
  expect(screen.getByLabelText("You: on this flight")).toBeOnTheScreen();
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(
    (bodies[0] as { transport: { flight: { travellers: string[] } } }).transport.flight.travellers,
  ).toEqual([ME]);
});
