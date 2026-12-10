import type { ApiClient, Itinerary, Trip } from "@detour/shared";
import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AppState } from "react-native";

import { useBackend } from "../api/BackendProvider";
import { call } from "../api/unwrap";
import { keys } from "../data/actions";
import { useData } from "../data/DataProvider";
import {
  DEFAULT_REMINDER_HOURS,
  type PlanInput,
  planReminders,
  reminderChanges,
} from "../domain/checkins";
import { type Route, useNavigation } from "../nav/Navigator";
import type { CheckinTap, Notifier, PermissionState } from "./notifier";
import type { ReminderStore } from "./store";

// Keeps the check-in reminders on the phone in step with the plans (ADR 035 decisions 7 to 11).
// It reads the person's current trips and each one's active plan through the app's own cache, works
// out which reminders they call for, and makes the phone's scheduled set match: it cancels what is
// no longer true and schedules what is missing. It runs when the app starts, when the app comes
// back to the front, and whenever a trip, a plan or a setting changes (an edit, a deletion, a
// shared trip's 60 s refresh). It never runs while the app is closed: a change made by someone else
// is picked up the next time the app opens (docs/known-limitations.md).

/** A read made in this session within this long is used as it is. */
const FRESH_MS = 60_000;
/** Coming back to the front reads again, but not more often than this. */
const FOREGROUND_MS = 60_000;

export type RemindersApi = {
  notifier: Notifier;
  store: ReminderStore;
  /** The permission as last read; null before the first read. */
  permission: PermissionState | null;
  /** Read the permission again (it can be changed in Android's settings). */
  refreshPermission: () => Promise<PermissionState>;
  /** Show Android's prompt (the caller has said why first). */
  requestPermission: () => Promise<PermissionState>;
  /** Save the user's choice for a flight on this phone: whole hours before, or null for off. */
  setReminder: (itemId: string, tripId: string, hours: number | null) => Promise<void>;
  /** Forget a flight's setting (the leg was removed). */
  forgetReminder: (itemId: string) => Promise<void>;
  /** Bring the phone's reminders in line with the plans now. */
  sync: (force?: boolean) => Promise<void>;
  /** The reminders' clock (the phone's, or a test's). */
  now: () => number;
};

const RemindersContext = createContext<RemindersApi | null>(null);

export function useReminders(): RemindersApi {
  const value = useContext(RemindersContext);
  if (!value) throw new Error("useReminders must be used inside a RemindersProvider");
  return value;
}

/** Where a tap on a reminder goes: the trip, on the day of the flight. */
export function routeForTap(tap: CheckinTap): Route[] {
  return [
    { name: "trips" },
    { name: "tripOverview", tripId: tap.tripId, day: tap.day, itemId: tap.itemId },
  ];
}

export function RemindersProvider({
  notifier,
  store,
  now = Date.now,
  autoSync = true,
  children,
}: {
  notifier: Notifier;
  store: ReminderStore;
  /** The clock: the phone's, or a test's. */
  now?: () => number;
  /** Tests that do not look at reminders turn the background reading off. */
  autoSync?: boolean;
  children: ReactNode;
}) {
  const { state } = useBackend();
  const data = useData();
  const nav = useNavigation();
  const client: ApiClient | null = state.phase === "ready" ? state.connection.client : null;
  const [permission, setPermission] = useState<PermissionState | null>(null);

  // The latest of these, without making them dependencies of the work below.
  const latest = useRef({ client, nav, now });
  useEffect(() => {
    latest.current = { client, nav, now };
  });

  // A trip or plan read through the app's cache: this session's read when it is recent, else from
  // the server, else the copy kept on the phone, so reminders follow the plan offline too.
  const readThrough = useCallback(
    async <T,>(key: string, load: (c: ApiClient) => Promise<T>, force: boolean) => {
      const held = data.memory.get(key);
      const fresh = held?.fetchedInSession && Date.now() - held.savedAt < FRESH_MS;
      if (held && fresh && !force) return held.data as T;
      const c = latest.current.client;
      if (c) {
        try {
          let request = data.inflight.get(key) as Promise<T> | undefined;
          if (!request) {
            request = load(c).finally(() => data.inflight.delete(key));
            data.inflight.set(key, request);
          }
          const value = await request;
          data.put(key, value, true);
          return value;
        } catch {
          // Offline or the server is down: fall back to the copy on the phone.
        }
      }
      if (held) return held.data as T;
      const saved = await data.cache.get<T>(key);
      if (!saved) return null;
      data.memory.set(key, { data: saved.value, savedAt: saved.savedAt, fetchedInSession: false });
      return saved.value;
    },
    [data],
  );

  const syncOnce = useCallback(
    async (force: boolean) => {
      const trips = await readThrough<Trip[]>(keys.trips, (c) => call(c.GET("/v1/trips")), force);
      if (!trips) return; // nothing is known: leave the phone's reminders as they are
      const nowMs = latest.current.now();
      // A trip whose last day is more than two days past cannot have a reminder ahead.
      const since = new Date(nowMs - 2 * 86_400_000).toISOString().slice(0, 10);
      const tripIds = new Set(trips.map((t) => t.id));
      const known = new Set<string>();
      const plans: PlanInput[] = [];
      for (const trip of trips) {
        const planId = trip.selected_itinerary_id;
        if (trip.status !== "active" || !planId || !trip.start_date || !trip.end_date) {
          known.add(trip.id); // nothing to remind about, so any reminder of it is stale
          continue;
        }
        if (trip.end_date < since) {
          known.add(trip.id);
          continue;
        }
        const plan = await readThrough<Itinerary>(
          keys.itinerary(planId),
          (c) =>
            call(
              c.GET("/v1/itineraries/{itinerary_id}", {
                params: { path: { itinerary_id: planId } },
              }),
            ),
          force,
        );
        if (plan) {
          known.add(trip.id);
          plans.push({ trip, plan });
        }
      }
      await store.removeTripsExcept([...tripIds]);
      const settings = new Map((await store.all()).map((s) => [s.itemId, s]));
      const granted = await notifier.permission();
      setPermission(granted);
      const changes = reminderChanges({
        wanted: planReminders(plans, settings, nowMs),
        scheduled: await notifier.scheduled(),
        tripIds,
        known,
        canSchedule: granted.status === "granted",
      });
      // One failing change never stops the others.
      for (const id of changes.cancel) await notifier.cancel(id).catch(() => undefined);
      for (const reminder of changes.schedule) {
        await notifier.schedule(reminder).catch(() => undefined);
      }
    },
    [readThrough, store, notifier],
  );

  // One run at a time; a change that arrives during a run asks for one more when it ends.
  const running = useRef<Promise<void> | null>(null);
  const again = useRef<{ force: boolean } | null>(null);
  const sync = useCallback(
    (force = false): Promise<void> => {
      if (running.current) {
        again.current = { force: force || (again.current?.force ?? false) };
        return running.current;
      }
      const run = (async () => {
        let next = force;
        for (;;) {
          again.current = null;
          try {
            await syncOnce(next);
          } catch {
            // The reminders stay as they were; the next change tries again.
          }
          if (!again.current) break;
          next = (again.current as { force: boolean }).force;
        }
      })().finally(() => {
        running.current = null;
      });
      running.current = run;
      return run;
    },
    [syncOnce],
  );

  // When the app starts and the server is reached, and again when the connection is remade.
  useEffect(() => {
    if (autoSync) void sync();
  }, [autoSync, sync, client]);

  // After any change to a trip or a plan: an edit, a deletion, a read of a shared trip.
  useEffect(() => {
    if (!autoSync) return;
    return data.subscribe((key) => {
      if (key === "" || key === keys.trips || key.startsWith("itinerary:")) void sync();
    });
  }, [autoSync, data, sync]);

  // Back at the front: read again (a partner may have changed a flight, or notifications may have
  // been allowed in Android's settings).
  const lastForeground = useRef(0);
  useEffect(() => {
    const sub = AppState.addEventListener("change", (next) => {
      if (next !== "active") return;
      void notifier.permission().then(setPermission, () => undefined);
      const at = latest.current.now();
      if (!autoSync || at - lastForeground.current < FOREGROUND_MS) return;
      lastForeground.current = at;
      void sync(true);
    });
    return () => sub.remove();
  }, [autoSync, notifier, sync]);

  useEffect(() => {
    void notifier.permission().then(setPermission, () => undefined);
  }, [notifier]);

  // A tap on a reminder opens the trip on that day (once per delivered notification).
  const handled = useRef(new Set<string>());
  useEffect(() => {
    const open = (tap: CheckinTap) => {
      if (handled.current.has(tap.id)) return;
      handled.current.add(tap.id);
      latest.current.nav.resetTo(routeForTap(tap));
    };
    const stop = notifier.onTap(open);
    void notifier.openedWith().then(
      (tap) => tap && open(tap),
      () => undefined,
    );
    return stop;
  }, [notifier]);

  const refreshPermission = useCallback(async () => {
    const p = await notifier.permission();
    setPermission(p);
    return p;
  }, [notifier]);
  const requestPermission = useCallback(async () => {
    const p = await notifier.request();
    setPermission(p);
    void sync(); // a reminder waiting for the permission is scheduled now
    return p;
  }, [notifier, sync]);

  const setReminder = useCallback(
    async (itemId: string, tripId: string, hours: number | null) => {
      // Only a choice that differs from the default is kept.
      if (hours === DEFAULT_REMINDER_HOURS) await store.remove(itemId);
      else await store.put({ itemId, tripId, hours });
      if (autoSync) void sync();
    },
    [store, autoSync, sync],
  );
  const forgetReminder = useCallback(
    async (itemId: string) => {
      await store.remove(itemId);
      if (autoSync) void sync();
    },
    [store, autoSync, sync],
  );

  const value = useMemo<RemindersApi>(
    () => ({
      notifier,
      store,
      permission,
      refreshPermission,
      requestPermission,
      setReminder,
      forgetReminder,
      sync,
      now,
    }),
    [
      notifier,
      store,
      permission,
      refreshPermission,
      requestPermission,
      setReminder,
      forgetReminder,
      sync,
      now,
    ],
  );
  return <RemindersContext.Provider value={value}>{children}</RemindersContext.Provider>;
}
