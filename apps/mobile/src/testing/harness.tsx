import { type ReactNode, useState } from "react";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { type BackendState, BackendContext } from "../api/BackendProvider";
import type { Connection } from "../api/connect";
import { type CacheStore, createMemoryStore } from "../cache/store";
import { DataProvider } from "../data/DataProvider";
import { DocumentsProvider } from "../documents/DocumentsProvider";
import { type TripExtrasStore, createMemoryExtrasStore } from "../documents/extras";
import { type DocumentStore, createMemoryDocumentStore } from "../documents/store";
import {
  type FakeExchange,
  type FakeFiles,
  createFakeExchange,
  createFakeFiles,
} from "./fakeFiles";
import { type Route, NavigationProvider } from "../nav/Navigator";
import type { Notifier } from "../notifications/notifier";
import { RemindersProvider } from "../notifications/RemindersProvider";
import { type ReminderStore, createMemoryReminderStore } from "../notifications/store";
import { type FakeClient, createFakeClient } from "./fakeClient";
import { createFakeNotifier } from "./fakeNotifier";
import { type FakePusher, createFakePusher } from "./fakePusher";
import { AlertsProvider } from "../notifications/AlertsProvider";

export const MAP_CONFIG = {
  style_url: "https://tiles.example.org/styles/test",
  attribution: [
    { text: "OpenFreeMap", url: "https://openfreemap.org" },
    { text: "Data from OpenStreetMap", url: "https://www.openstreetmap.org/copyright" },
  ],
};

export function makeConnection(client: FakeClient = createFakeClient({})): Connection {
  return {
    health: { status: "ok", service: "detour-api", version: "0.1.0", release: "abcdef1234" },
    config: { config_version: "1", map: MAP_CONFIG, flight_alerts_available: true },
    installationId: "11111111-2222-3333-4444-555555555555",
    personId: "11111111-2222-3333-4444-555555555555",
    registered: false,
    client,
  } as unknown as Connection;
}

type Props = {
  children: ReactNode;
  /** The client the screens will call. Ignored when `state` is given. */
  client?: FakeClient;
  state?: BackendState;
  cache?: CacheStore;
  initial?: Route;
  retry?: () => void;
  /** The documents on the "device" (ADR 023). */
  documents?: DocumentStore;
  /** Album links and covers from the phone (ADR 031). */
  extras?: TripExtrasStore;
  files?: FakeFiles;
  /** The trip file's reading, writing and sharing (ADR 028). */
  exchange?: FakeExchange;
  /** The phone's notifications (ADR 035). Giving one turns the reminders' background reading on;
   * without it the screens get a phone that allows notifications and nothing reads the plans. */
  notifier?: Notifier;
  /** Check-in reminder settings kept on the phone. */
  reminders?: ReminderStore;
  /** The clock of the reminders; a fake notifier's `now` for a test with a fake clock. */
  now?: () => number;
  /** The phone's push service for flight alerts (ADR 037). Giving one turns the alerts' start-up
   * read of the server on; without it nothing asks the server about them. */
  pusher?: FakePusher;
};

/** Backend, saved-data cache and navigation around a screen, with a fake server. */
export function Harness({
  children,
  client = createFakeClient({}),
  state,
  cache = createMemoryStore(),
  initial,
  retry = () => {},
  documents = createMemoryDocumentStore(),
  extras = createMemoryExtrasStore(),
  files = createFakeFiles(),
  exchange = createFakeExchange(),
  notifier,
  reminders,
  now,
  pusher,
}: Props) {
  // Stable for the life of the harness, so a re-render never forgets what a screen saved.
  const [defaultNotifier] = useState(() => createFakeNotifier());
  const [defaultReminders] = useState(() => createMemoryReminderStore());
  const [defaultPusher] = useState(() => createFakePusher());
  const backend: BackendState = state ?? { phase: "ready", connection: makeConnection(client) };
  return (
    <SafeAreaProvider
      initialMetrics={{
        frame: { x: 0, y: 0, width: 360, height: 740 },
        insets: { top: 0, left: 0, right: 0, bottom: 0 },
      }}
    >
      <BackendContext.Provider value={{ state: backend, apiUrl: "https://api.example.org", retry }}>
        <DataProvider cache={cache}>
          <DocumentsProvider store={documents} extras={extras} files={files} exchange={exchange}>
            <NavigationProvider initial={initial}>
              <RemindersProvider
                notifier={notifier ?? defaultNotifier}
                store={reminders ?? defaultReminders}
                autoSync={notifier !== undefined}
                {...(now ? { now } : {})}
              >
                <AlertsProvider
                  notifier={notifier ?? defaultNotifier}
                  pusher={pusher ?? defaultPusher}
                  autoStart={pusher !== undefined}
                >
                  {children}
                </AlertsProvider>
              </RemindersProvider>
            </NavigationProvider>
          </DocumentsProvider>
        </DataProvider>
      </BackendContext.Provider>
    </SafeAreaProvider>
  );
}
