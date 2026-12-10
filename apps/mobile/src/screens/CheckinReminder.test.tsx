import type { Day, Itinerary } from "@detour/shared";
import { fireEvent, render, screen, waitFor } from "@testing-library/react-native";

import { AppContent } from "../App";
import { createMemoryReminderStore } from "../notifications/store";
import { createFakeClient } from "../testing/fakeClient";
import { type FakeNotifier, createFakeNotifier } from "../testing/fakeNotifier";
import { ESSENTIALS_ID, TRIP_ID, makeFlight, makeItinerary, makeTrip } from "../testing/fixtures";
import { Harness } from "../testing/harness";

jest.setTimeout(30_000);

// The check-in reminder on a flight leg (ADR 035 decisions 7 to 11): on by default at 48 h, the hours
// the user's, kept on this phone, and the notification permission asked for only when a flight is
// saved with its reminder on, after saying why. The server and the phone are faked.

type Body = Record<string, unknown>;

function planWith(extra: (days: Day[]) => void = () => {}): Itinerary {
  const plan = makeItinerary("essentials", { status: "selected" });
  extra(plan.days);
  return plan;
}
const withFlight = (days: Day[]) => {
  days[0]!.items.push(makeFlight({ day_id: days[0]!.id, position: 6 }));
};

async function showForm(options: {
  route?: { day?: number; itemId?: string };
  plan?: Itinerary;
  notifier?: FakeNotifier;
  reminders?: ReturnType<typeof createMemoryReminderStore>;
  handlers?: Record<string, unknown>;
}) {
  const notifier = options.notifier ?? createFakeNotifier();
  const reminders = options.reminders ?? createMemoryReminderStore();
  const client = createFakeClient({
    "GET /v1/trips": () => [makeTrip({ selected_itinerary_id: ESSENTIALS_ID })],
    "GET /v1/itineraries/{itinerary_id}": () => options.plan ?? planWith(),
    "GET /v1/trips/{trip_id}/stays": () => [],
    "GET /v1/timezones/suggest": () => ({ timezone: "Europe/Vienna", city_name: "Vienna" }),
    ...options.handlers,
  } as never);
  await render(
    <Harness
      client={client}
      notifier={notifier}
      now={notifier.now}
      reminders={reminders}
      initial={{
        name: "transportLeg",
        tripId: TRIP_ID,
        itineraryId: ESSENTIALS_ID,
        ...options.route,
      }}
    >
      <AppContent />
    </Harness>,
  );
  await screen.findByTestId("leg-mode", {}, { timeout: 5000 });
  return { client, notifier, reminders };
}

const posted = (bodies: Body[], itemId = "fl1") => ({
  "POST /v1/itineraries/{itinerary_id}/days/{day_index}/items": ({ body }: { body: Body }) => {
    bodies.push(body);
    return makeFlight({ id: itemId });
  },
});

/** A flight Lisbon to Rome at 21:00, entered by its length, ready to save. */
async function fillNewFlight(start = "21:00") {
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
  if (start) await fireEvent.changeText(screen.getByTestId("leg-start"), start);
  await fireEvent.changeText(screen.getByTestId("leg-length"), "170");
}

const left = () => waitFor(() => expect(screen.queryByTestId("leg-save")).toBeNull());

test("only a flight has a reminder, on by default at 48 h, and the form says what it is", async () => {
  await showForm({});
  expect(screen.queryByTestId("leg-remind")).toBeNull();
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
  expect(screen.getByLabelText("Remind me to check in: on")).toBeTruthy();
  expect(screen.getByTestId("leg-remind-hours")).toHaveDisplayValue("48");
  expect(screen.getByText(/Kept on this phone only/)).toBeTruthy();
  expect(screen.getByText(/Android may deliver it a few minutes late/)).toBeTruthy();
  // No airline rule, link or deadline is promised.
  expect(screen.getByText(/does not know your airline's check-in rules or links/)).toBeTruthy();
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-train"));
  expect(screen.queryByTestId("leg-remind")).toBeNull();
});

test("a reminder needs a start time and a departure zone, and the form says so", async () => {
  await showForm({});
  await fireEvent.press(screen.getByTestId("leg-mode"));
  await fireEvent.press(screen.getByTestId("leg-mode-flight"));
  // The home airport gives the departure zone, but there is no start time yet.
  expect(await screen.findByTestId("leg-remind-needs")).toBeTruthy();
  await fireEvent.changeText(screen.getByTestId("leg-start"), "21:00");
  await waitFor(() => expect(screen.queryByTestId("leg-remind-needs")).toBeNull());
});

test("a new flight asks for notifications after saying why, then is saved with the reminder on", async () => {
  const bodies: Body[] = [];
  const { notifier, reminders } = await showForm({
    notifier: createFakeNotifier({ permission: "undetermined" }),
    handlers: posted(bodies),
  });
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-save"));
  expect(
    await screen.findByText(
      "Detour needs permission to show notifications so it can remind you to check in, 48 h before departure.",
    ),
  ).toBeTruthy();
  // Nothing was asked, and nothing saved, until the user agrees.
  expect(notifier.asked()).toBe(0);
  expect(bodies).toEqual([]);
  await fireEvent.press(screen.getByTestId("leg-remind-allow"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(notifier.asked()).toBe(1);
  // The default is not stored: a flight with no row has it.
  expect(await reminders.all()).toEqual([]);
  // The server is never told about the reminder.
  expect(JSON.stringify(bodies[0])).not.toMatch(/remind|hours/i);
  await left();
});

test("refusing the prompt saves the flight with the reminder off and says how to allow it", async () => {
  const bodies: Body[] = [];
  const { notifier, reminders } = await showForm({
    notifier: createFakeNotifier({ permission: "undetermined", answer: "denied" }),
    handlers: posted(bodies),
  });
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-save"));
  await fireEvent.press(await screen.findByTestId("leg-remind-allow"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(await reminders.all()).toEqual([{ itemId: "fl1", tripId: TRIP_ID, hours: null }]);
  expect(await screen.findByTestId("leg-remind-notice")).toHaveTextContent(
    /Notifications are not allowed for Detour, so this flight has no check-in reminder\. To get one, allow notifications for Detour in Android's settings/,
  );
  expect(screen.getByTestId("leg-save")).toBeTruthy(); // still on the form until OK
  await fireEvent.press(screen.getByTestId("leg-remind-ok"));
  await left();
  expect(notifier.asked()).toBe(1);
});

test("'Save without a reminder' never shows Android's prompt", async () => {
  const bodies: Body[] = [];
  const { notifier, reminders } = await showForm({
    notifier: createFakeNotifier({ permission: "undetermined" }),
    handlers: posted(bodies),
  });
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-save"));
  await fireEvent.press(await screen.findByText("Save without a reminder"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(notifier.asked()).toBe(0);
  expect((await reminders.all())[0]).toMatchObject({ hours: null });
});

test("with the permission already given the flight is saved without a prompt, with the user's hours", async () => {
  const bodies: Body[] = [];
  const { notifier, reminders } = await showForm({ handlers: posted(bodies) });
  await fillNewFlight();
  await fireEvent.changeText(screen.getByTestId("leg-remind-hours"), "24");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(notifier.asked()).toBe(0);
  expect(await reminders.all()).toEqual([{ itemId: "fl1", tripId: TRIP_ID, hours: 24 }]);
  await left();
});

test("a reminder turned off asks for nothing and is stored as off", async () => {
  const bodies: Body[] = [];
  const { notifier, reminders } = await showForm({
    notifier: createFakeNotifier({ permission: "undetermined" }),
    handlers: posted(bodies),
  });
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-remind"));
  expect(screen.getByLabelText("Remind me to check in: off")).toBeTruthy();
  expect(screen.queryByTestId("leg-remind-hours")).toBeNull();
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(notifier.asked()).toBe(0);
  expect(await reminders.all()).toEqual([{ itemId: "fl1", tripId: TRIP_ID, hours: null }]);
});

test("without a start time no permission is asked: there is nothing to remind for", async () => {
  const bodies: Body[] = [];
  const { notifier } = await showForm({
    notifier: createFakeNotifier({ permission: "undetermined" }),
    handlers: posted(bodies),
  });
  await fillNewFlight("");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(bodies).toHaveLength(1));
  expect(notifier.asked()).toBe(0);
});

test("hours outside 1 to 72 stop the save and say why", async () => {
  await showForm({});
  await fillNewFlight();
  await fireEvent.changeText(screen.getByTestId("leg-remind-hours"), "0");
  expect(screen.getByText("Problem: 1 to 72 whole hours")).toBeTruthy();
  expect(screen.getByTestId("leg-save")).toBeDisabled();
  await fireEvent.changeText(screen.getByTestId("leg-remind-hours"), "73");
  expect(screen.getByTestId("leg-save")).toBeDisabled();
  await fireEvent.changeText(screen.getByTestId("leg-remind-hours"), "72");
  expect(screen.getByTestId("leg-save")).toBeEnabled();
});

test("a flight whose reminder time has passed is saved and the form says no reminder was set", async () => {
  const bodies: Body[] = [];
  // 24 h before departure (2027-05-01 20:00 UTC): inside the 48 h.
  const notifier = createFakeNotifier({ start: Date.UTC(2027, 3, 30, 20, 0, 0) });
  await showForm({ notifier, handlers: posted(bodies) });
  await fillNewFlight();
  await fireEvent.press(screen.getByTestId("leg-save"));
  expect(await screen.findByTestId("leg-remind-notice")).toHaveTextContent(
    "This flight leaves in less than 48 h, so the reminder time has already passed and none was set.",
  );
  await fireEvent.press(screen.getByTestId("leg-remind-ok"));
  await left();
});

test("a saved flight shows this phone's choice, and a changed one is stored", async () => {
  const patches: Body[] = [];
  const reminders = createMemoryReminderStore([{ itemId: "fl1", tripId: TRIP_ID, hours: 6 }]);
  await showForm({
    route: { itemId: "fl1" },
    plan: planWith(withFlight),
    reminders,
    handlers: {
      "PATCH /v1/items/{item_id}": ({ body }: { body: Body }) => {
        patches.push(body);
        return makeFlight();
      },
    },
  });
  expect(await screen.findByDisplayValue("6")).toBeTruthy();
  await fireEvent.changeText(screen.getByTestId("leg-remind-hours"), "48");
  await fireEvent.press(screen.getByTestId("leg-save"));
  await waitFor(() => expect(patches).toHaveLength(1));
  // Back to the default: the row goes.
  expect(await reminders.all()).toEqual([]);
  expect(JSON.stringify(patches[0])).not.toMatch(/remind/i);
});

test("a flight whose reminder was turned off opens with it off", async () => {
  const reminders = createMemoryReminderStore([{ itemId: "fl1", tripId: TRIP_ID, hours: null }]);
  await showForm({ route: { itemId: "fl1" }, plan: planWith(withFlight), reminders });
  await waitFor(() => expect(screen.getByLabelText("Remind me to check in: off")).toBeTruthy());
});

test("removing the flight forgets its reminder setting", async () => {
  const reminders = createMemoryReminderStore([{ itemId: "fl1", tripId: TRIP_ID, hours: 6 }]);
  await showForm({
    route: { itemId: "fl1" },
    plan: planWith(withFlight),
    reminders,
    handlers: { "DELETE /v1/items/{item_id}": () => undefined },
  });
  await fireEvent.press(screen.getByTestId("leg-remove"));
  await fireEvent.press(await screen.findByText("Yes, remove it"));
  await waitFor(async () => expect(await reminders.all()).toEqual([]));
});

test("blocked notifications are said where the reminder is set", async () => {
  await showForm({
    notifier: createFakeNotifier({ permission: "denied", canAskAgain: false }),
    route: { itemId: "fl1" },
    plan: planWith(withFlight),
  });
  expect(await screen.findByTestId("leg-remind-blocked")).toHaveTextContent(
    /Notifications are blocked for Detour\. To get this reminder, allow them in Android settings/,
  );
});

test("turning the reminder on again after a refusal asks again while Android still allows it", async () => {
  const reminders = createMemoryReminderStore([{ itemId: "fl1", tripId: TRIP_ID, hours: null }]);
  const notifier = createFakeNotifier({ permission: "denied", canAskAgain: true });
  await showForm({ notifier, route: { itemId: "fl1" }, plan: planWith(withFlight), reminders });
  await waitFor(() => expect(screen.getByLabelText("Remind me to check in: off")).toBeTruthy());
  await fireEvent.press(screen.getByTestId("leg-remind"));
  await fireEvent.press(await screen.findByTestId("leg-remind-allow"));
  await waitFor(() => expect(notifier.asked()).toBe(1));
  expect(screen.getByLabelText("Remind me to check in: on")).toBeTruthy();
});
