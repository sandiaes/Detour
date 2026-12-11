// Flight alerts on this phone (ADR 037 decisions 7 to 10): what the switch says in each state, how
// a failure to get the phone's push token is told apart, and how a tap on an alert is read.
// Pure: the phone's push service and the server are behind `notifications/AlertsProvider.tsx`.

/** The id of the Android channel the alerts arrive on; the server names the same one in each message
 * (`adapters/fcm.py`), and the phone creates it when the switch is turned on. */
export const ALERT_CHANNEL_ID = "flight-alerts";
export const ALERT_CHANNEL_NAME = "Flight alerts";
/** The `kind` the server puts in an alert's data. */
export const ALERT_KIND = "flight_alert";

/** Why this phone could not get a push token. */
export type PushFailure =
  /** Android reports no Google Play services (or no Firebase messaging service): never going to work. */
  | "no_play_services"
  /** This build of the app was made without the Firebase file: alerts were not set up in it. */
  | "not_in_build"
  /** Anything else: the network, Google's servers, a timeout. Trying again may work. */
  | "failed";

/**
 * Tells the failures of `getDevicePushTokenAsync()` apart by what Android and Firebase say. They
 * only give text, so the match is on the words they use. Nothing is logged or shown from it.
 * SERVICE_NOT_AVAILABLE and TIMEOUT are also what a missing connection looks like, so they are not
 * taken for "no Google Play services": only MISSING_INSTANCEID_SERVICE and the Play services
 * messages are.
 */
export function classifyTokenError(error: unknown): PushFailure {
  const e = error as { code?: unknown; message?: unknown } | null | undefined;
  const text = `${e?.code ?? ""} ${
    typeof e?.message === "string" ? e.message : String(error ?? "")
  }`.toLowerCase();
  if (
    text.includes("missing_instanceid_service") ||
    text.includes("google play services") ||
    text.includes("play_services") ||
    text.includes("play services")
  ) {
    return "no_play_services";
  }
  if (
    text.includes("firebaseapp") ||
    text.includes("google-services") ||
    text.includes("default firebase") ||
    text.includes("fcm is not configured")
  ) {
    return "not_in_build";
  }
  return "failed";
}

export type AlertsView =
  /** Not known yet (reading the server). */
  | { phase: "loading" }
  /** The server could not be asked: nothing is claimed either way. */
  | { phase: "unknown" }
  /** The server has no push key: "Alerts are not set up on the server". */
  | { phase: "server_off" }
  /** This phone cannot receive them. */
  | { phase: "unsupported" }
  | { phase: "off" | "on"; working?: boolean; problem?: string | null };

export const SERVER_OFF_TEXT = "Alerts are not set up on the server.";
export const UNSUPPORTED_TEXT =
  "This phone cannot receive alerts: it has no Google Play services. Status still shows in the trip.";
export const NOT_IN_BUILD_TEXT = "Alerts are not set up in this build of the app.";
export const TOKEN_FAILED_TEXT =
  "Could not reach Google to set this phone up for alerts. Check the connection and try again.";
export const PERMISSION_TEXT =
  "Notifications are not allowed for Detour. To get alerts, allow them in Android settings: Apps, Detour, Notifications.";

/** The line under the switch's title. */
export function alertsDetail(view: AlertsView): string {
  switch (view.phase) {
    case "loading":
      return "Checking…";
    case "unknown":
      return "Could not check right now. Try again when the server is reachable.";
    case "server_off":
      return SERVER_OFF_TEXT;
    case "unsupported":
      return UNSUPPORTED_TEXT;
    case "on":
      return "Gate changes, delays, cancellations and diversions of your flights";
    case "off":
      return "Off. Turn on to hear about gate changes, delays and cancellations";
  }
}

/** A tap on a flight alert, read from the data the server sent (all strings, as FCM requires). */
export type AlertTap = { tripId: string; day: number; itemId: string };

export function readAlertData(data: unknown): AlertTap | null {
  const d = data as Record<string, unknown> | null | undefined;
  if (!d || d.kind !== ALERT_KIND) return null;
  const day = Number(d.day);
  if (typeof d.trip_id !== "string" || !d.trip_id || !Number.isInteger(day) || day < 1) {
    return null;
  }
  return {
    tripId: d.trip_id,
    day,
    itemId: typeof d.item_id === "string" ? d.item_id : "",
  };
}
