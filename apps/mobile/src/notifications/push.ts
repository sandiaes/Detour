import type { PushFailure } from "../domain/pushAlerts";

// What the app needs from the phone's push service (ADR 037 decisions 7 and 8), as a small
// interface so the switch is tested with a fake phone (testing/fakePusher.ts) and never reaches
// the native module. The device's own is in `device.ts`.

export type TokenResult = { ok: true; token: string } | { ok: false; reason: PushFailure };

export interface Pusher {
  /** Creates the "Flight alerts" channel the server's messages name (Android). */
  ensureChannel(): Promise<void>;
  /** The phone's raw FCM registration token (no Expo account or project), or why there is none.
   * Asking registers this phone with Firebase, so it is only done once the user turned alerts on. */
  getToken(): Promise<TokenResult>;
  /** Called when Firebase gives the phone a new token. Returns the way to stop listening. */
  onTokenChange(listener: (token: string) => void): () => void;
}
