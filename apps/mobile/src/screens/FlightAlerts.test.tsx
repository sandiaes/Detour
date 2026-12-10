import { fireEvent, render, screen, waitFor } from "@testing-library/react-native";

import { AppContent } from "../App";
import { PERMISSION_TEXT, SERVER_OFF_TEXT, UNSUPPORTED_TEXT } from "../domain/pushAlerts";
import { createFakeClient } from "../testing/fakeClient";
import { createFakeNotifier } from "../testing/fakeNotifier";
import { type FakePusher, createFakePusher } from "../testing/fakePusher";
import { Harness, makeConnection } from "../testing/harness";

jest.setTimeout(30_000);

// "Flight alerts on this phone" under More (ADR 037 decisions 7 and 10): the server says whether the
// switch is on; turning it on asks for the permission, then for the phone's token, and sends it.

const DEVICE = "11111111-2222-3333-4444-555555555555";
const TOKEN = "fake-fcm-token:APA91b-0123456789abcdef";

function me(pushEnabled: boolean) {
  return {
    person_id: DEVICE,
    device_id: DEVICE,
    display_name: null,
    people: [],
    devices: [
      {
        id: DEVICE,
        added_at: "2026-11-12T10:00:00Z",
        last_seen_at: "2026-11-16T10:00:00Z",
        this_device: true,
        push_enabled: pushEnabled,
      },
    ],
    recovery_code_created_at: null,
  };
}

async function open(
  options: {
    enabled?: boolean;
    pusher?: FakePusher;
    notifier?: ReturnType<typeof createFakeNotifier>;
    serverOff?: boolean;
    handlers?: Record<string, unknown>;
  } = {},
) {
  const pusher = options.pusher ?? createFakePusher({ token: TOKEN });
  const notifier = options.notifier ?? createFakeNotifier({ permission: "granted" });
  const client = createFakeClient({
    "GET /v1/me": () => me(options.enabled ?? false),
    "GET /v1/trips": () => [],
    "PUT /v1/me/devices/{device_id}/push-token": () => undefined,
    "DELETE /v1/me/devices/{device_id}/push-token": () => undefined,
    ...options.handlers,
  } as never);
  const connection = makeConnection(client);
  const state = options.serverOff
    ? {
        phase: "ready" as const,
        connection: {
          ...connection,
          config: { ...connection.config, flight_alerts_available: false },
        },
      }
    : undefined;
  await render(
    <Harness
      client={client}
      {...(state ? { state } : {})}
      notifier={notifier}
      now={notifier.now}
      pusher={pusher}
      initial={{ name: "more" }}
    >
      <AppContent />
    </Harness>,
  );
  return { client, pusher, notifier };
}

const puts = (client: { calls: { method: string; path: string; body: unknown }[] }) =>
  client.calls.filter((c) => c.method === "PUT" && c.path.endsWith("/push-token"));

test("the switch starts off, and nothing is asked of Firebase", async () => {
  const { pusher, client } = await open();
  expect(await screen.findByText(/^Off\. Turn on/)).toBeOnTheScreen();
  expect(pusher.asked()).toBe(0);
  expect(puts(client)).toHaveLength(0);
});

test("turning it on creates the channel, takes the token and sends it", async () => {
  const { client, pusher } = await open();
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  expect(await screen.findByText(/Gate changes, delays/)).toBeOnTheScreen();
  expect(pusher.channels()).toBe(1);
  expect(pusher.asked()).toBe(1);
  expect(puts(client)).toHaveLength(1);
  expect(puts(client)[0]!.body).toEqual({ token: TOKEN, platform: "android" });
  expect(client.calls.find((c) => c.method === "PUT")?.params).toEqual({ device_id: DEVICE });
});

test("the permission is asked for when it was not given, and a refusal leaves the switch off", async () => {
  const notifier = createFakeNotifier({
    permission: "denied",
    canAskAgain: true,
    answer: "denied",
  });
  const { client, pusher } = await open({ notifier });
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  expect(await screen.findByText(PERMISSION_TEXT)).toBeOnTheScreen();
  expect(notifier.asked()).toBe(1);
  // No permission: the phone is not registered with Firebase and nothing is sent.
  expect(pusher.asked()).toBe(0);
  expect(puts(client)).toHaveLength(0);
  expect(screen.getByText(/^Off\. Turn on/)).toBeOnTheScreen();
});

test("a phone without Google Play services says so, and the switch cannot be turned on", async () => {
  const pusher = createFakePusher({ failWith: "no_play_services" });
  const { client } = await open({ pusher });
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  expect(await screen.findByText(UNSUPPORTED_TEXT)).toBeOnTheScreen();
  expect(puts(client)).toHaveLength(0);
  await fireEvent.press(screen.getByTestId("more-flight-alerts"));
  expect(pusher.asked()).toBe(1);
});

test("a build without the Firebase file says alerts are not set up in it", async () => {
  await open({ pusher: createFakePusher({ failWith: "not_in_build" }) });
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  expect(await screen.findByTestId("more-flight-alerts-problem")).toHaveTextContent(
    /not set up in this build/,
  );
});

test("a failed token is told, and trying again works", async () => {
  const pusher = createFakePusher({ failWith: "failed", token: TOKEN });
  const { client } = await open({ pusher });
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  expect(await screen.findByTestId("more-flight-alerts-problem")).toHaveTextContent(
    /Could not reach Google/,
  );
  pusher.failWith = null;
  await fireEvent.press(screen.getByTestId("more-flight-alerts"));
  await waitFor(() => expect(puts(client)).toHaveLength(1));
  expect(screen.queryByTestId("more-flight-alerts-problem")).toBeNull();
});

test("a server that cannot save the token leaves the switch off with a message", async () => {
  await open({
    handlers: {
      "PUT /v1/me/devices/{device_id}/push-token": () => ({
        status: 500,
        body: { error: { code: "internal", message: "x" } },
      }),
    },
  });
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  expect(await screen.findByTestId("more-flight-alerts-problem")).toBeOnTheScreen();
  expect(screen.getByText(/^Off\. Turn on/)).toBeOnTheScreen();
});

test("turning it off deletes the token on the server", async () => {
  const { client } = await open({ enabled: true });
  await fireEvent.press(await screen.findByTestId("more-flight-alerts"));
  await waitFor(() =>
    expect(client.calls.find((c) => c.method === "DELETE")?.params).toEqual({ device_id: DEVICE }),
  );
  expect(await screen.findByText(/^Off\. Turn on/)).toBeOnTheScreen();
});

test("when the server is not set up for alerts the row says so and does nothing", async () => {
  const { client, pusher } = await open({ serverOff: true });
  expect(await screen.findByText(SERVER_OFF_TEXT)).toBeOnTheScreen();
  await fireEvent.press(screen.getByTestId("more-flight-alerts"));
  expect(pusher.asked()).toBe(0);
  expect(puts(client)).toHaveLength(0);
});

test("when the server cannot be asked, nothing is claimed", async () => {
  await open({
    handlers: {
      "GET /v1/me": () => {
        throw new TypeError("offline");
      },
    },
  });
  expect(await screen.findByText(/Could not check right now/)).toBeOnTheScreen();
});

test("at start, a phone with alerts on sends its token again, and again when Firebase rotates it", async () => {
  const { client, pusher } = await open({ enabled: true });
  await waitFor(() => expect(puts(client)).toHaveLength(1));
  expect(puts(client)[0]!.body).toEqual({ token: TOKEN, platform: "android" });
  pusher.rotate("rotated-token:APA91b-zzzzzzzzzzzzzzzz");
  await waitFor(() => expect(puts(client)).toHaveLength(2));
  expect(puts(client)[1]!.body).toEqual({
    token: "rotated-token:APA91b-zzzzzzzzzzzzzzzz",
    platform: "android",
  });
});

test("at start, a phone with alerts off is not registered with Firebase and a rotation is ignored", async () => {
  const { client, pusher } = await open({ enabled: false });
  await screen.findByText(/^Off\. Turn on/);
  pusher.rotate("rotated-token:APA91b-zzzzzzzzzzzzzzzz");
  expect(pusher.asked()).toBe(0);
  expect(puts(client)).toHaveLength(0);
});
