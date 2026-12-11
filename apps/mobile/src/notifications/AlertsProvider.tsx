import type { ApiClient } from "@detour/shared";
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

import { useBackend } from "../api/BackendProvider";
import { call, callEmpty } from "../api/unwrap";
import type { PersonInfo } from "../domain/devices";
import {
  type AlertsView,
  NOT_IN_BUILD_TEXT,
  PERMISSION_TEXT,
  TOKEN_FAILED_TEXT,
} from "../domain/pushAlerts";
import type { Notifier } from "./notifier";
import type { Pusher } from "./push";

// "Flight alerts on this phone" (ADR 037 decisions 7 and 10), the one switch under More.
//
// What the server holds is the truth: the switch is on when `GET /v1/me` says this phone has a push
// token there. Turning it on creates the alerts channel, asks Android for the notification
// permission if it was not given (the prompt appears only here, after the row has said what it is
// for), takes the phone's FCM token and sends it with `PUT /v1/me/devices/{id}/push-token`.
// Turning it off deletes the token on the server. While it is on, the token is sent again when the
// app starts and whenever Firebase gives the phone a new one. The phone is registered with Firebase
// (the token asked for) only after the user turned the switch on.
//
// A phone with no Google Play services gets no token: the switch then says so and stays off.

export type AlertsApi = {
  view: AlertsView;
  /** Read the server's answer (the More screen does when it opens). */
  load: () => Promise<void>;
  turnOn: () => Promise<void>;
  turnOff: () => Promise<void>;
};

const AlertsContext = createContext<AlertsApi | null>(null);

export function useFlightAlerts(): AlertsApi {
  const value = useContext(AlertsContext);
  if (!value) throw new Error("useFlightAlerts must be used inside an AlertsProvider");
  return value;
}

type Phone = { enabled: boolean };

async function readPhone(client: ApiClient): Promise<(Phone & { id: string }) | null> {
  const me = await call<PersonInfo>(client.GET("/v1/me"));
  const mine = me.devices.find((d) => d.this_device);
  return mine ? { id: mine.id, enabled: Boolean(mine.push_enabled) } : null;
}

export function AlertsProvider({
  notifier,
  pusher,
  autoStart = true,
  children,
}: {
  notifier: Notifier;
  pusher: Pusher;
  /** Tests that do not look at alerts turn the start-up read off. */
  autoStart?: boolean;
  children: ReactNode;
}) {
  const { state } = useBackend();
  const connection = state.phase === "ready" ? state.connection : null;
  const client: ApiClient | null = connection?.client ?? null;
  const available = connection?.config.flight_alerts_available ?? false;
  const [view, setView] = useState<AlertsView>({ phase: "loading" });
  // A phone found to have no Google Play services stays "unsupported" for the session.
  const unsupported = useRef(false);
  const phone = useRef<{ id: string; enabled: boolean } | null>(null);

  const latest = useRef({ client, available });
  useEffect(() => {
    latest.current = { client, available };
  });

  const sendToken = useCallback(async (token: string) => {
    const c = latest.current.client;
    const id = phone.current?.id;
    if (!c || !id) return;
    await callEmpty(
      c.PUT("/v1/me/devices/{device_id}/push-token", {
        params: { path: { device_id: id } },
        body: { token, platform: "android" },
      }),
    );
  }, []);

  const load = useCallback(async () => {
    const { client: c, available: ok } = latest.current;
    if (unsupported.current) return setView({ phase: "unsupported" });
    if (!c) return setView({ phase: "unknown" });
    if (!ok) return setView({ phase: "server_off" });
    try {
      const mine = await readPhone(c);
      if (!mine) return setView({ phase: "unknown" });
      phone.current = mine;
      setView({ phase: mine.enabled ? "on" : "off" });
    } catch {
      setView({ phase: "unknown" });
    }
  }, []);

  const turnOn = useCallback(async () => {
    const { client: c, available: ok } = latest.current;
    if (!c || !ok) return;
    const stay = (problem: string | null) => setView({ phase: "off", problem });
    setView({ phase: "off", working: true });
    try {
      if (!phone.current) {
        const mine = await readPhone(c);
        if (!mine) return stay(TOKEN_FAILED_TEXT);
        phone.current = mine;
      }
      // Android 13 and later: the prompt needs the channel to exist first.
      await pusher.ensureChannel();
      let permission = await notifier.permission();
      if (permission.status !== "granted") permission = await notifier.request();
      if (permission.status !== "granted") return stay(PERMISSION_TEXT);
      const got = await pusher.getToken();
      if (!got.ok) {
        if (got.reason === "no_play_services") {
          unsupported.current = true;
          return setView({ phase: "unsupported" });
        }
        return stay(got.reason === "not_in_build" ? NOT_IN_BUILD_TEXT : TOKEN_FAILED_TEXT);
      }
      await sendToken(got.token);
      phone.current = { id: phone.current.id, enabled: true };
      setView({ phase: "on" });
    } catch {
      stay(TOKEN_FAILED_TEXT);
    }
  }, [notifier, pusher, sendToken]);

  const turnOff = useCallback(async () => {
    const { client: c } = latest.current;
    const id = phone.current?.id;
    if (!c || !id) return;
    setView({ phase: "on", working: true });
    try {
      await callEmpty(
        c.DELETE("/v1/me/devices/{device_id}/push-token", {
          params: { path: { device_id: id } },
        }),
      );
      phone.current = { id, enabled: false };
      setView({ phase: "off" });
    } catch {
      setView({ phase: "on", problem: "Could not turn alerts off now. Try again." });
    }
  }, []);

  // At start, once the server is reached: if this phone has alerts on, send the token again (it may
  // have changed while the app was closed) and keep it current while the app runs.
  useEffect(() => {
    if (!autoStart || !client || !available) return;
    let cancelled = false;
    let stop: (() => void) | null = null;
    void (async () => {
      try {
        const mine = await readPhone(client);
        if (cancelled || !mine) return;
        phone.current = mine;
        if (!mine.enabled) return;
        const got = await pusher.getToken();
        if (cancelled || !got.ok) return;
        await sendToken(got.token);
        stop = pusher.onTokenChange((token) => {
          if (phone.current?.enabled) void sendToken(token).catch(() => undefined);
        });
        if (cancelled) stop();
      } catch {
        // The server could not be asked: the next start tries again.
      }
    })();
    return () => {
      cancelled = true;
      stop?.();
    };
  }, [autoStart, client, available, pusher, sendToken]);

  const value = useMemo<AlertsApi>(
    () => ({ view, load, turnOn, turnOff }),
    [view, load, turnOn, turnOff],
  );
  return <AlertsContext.Provider value={value}>{children}</AlertsContext.Provider>;
}
