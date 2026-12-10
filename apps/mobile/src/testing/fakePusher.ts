import type { PushFailure } from "../domain/pushAlerts";
import type { Pusher, TokenResult } from "../notifications/push";

// A phone's push service for tests (ADR 037): hands out a token, or says why it cannot, and lets
// a test rotate the token the way Firebase does.

export type FakePusher = Pusher & {
  /** What the phone gives when asked for its token. */
  token: string;
  /** Make the next asks fail (null: work again). */
  failWith: PushFailure | null;
  /** How many times the token was asked for (each ask registers the phone with Firebase). */
  asked: () => number;
  /** The channel was created. */
  channels: () => number;
  /** Firebase gives the phone a new token. */
  rotate: (token: string) => void;
};

export function createFakePusher(
  options: { token?: string; failWith?: PushFailure | null } = {},
): FakePusher {
  const listeners = new Set<(token: string) => void>();
  let asks = 0;
  let channels = 0;
  const pusher: FakePusher = {
    token: options.token ?? "fake-fcm-token:APA91b-0123456789abcdef",
    failWith: options.failWith ?? null,
    asked: () => asks,
    channels: () => channels,
    async ensureChannel() {
      channels += 1;
    },
    async getToken(): Promise<TokenResult> {
      asks += 1;
      if (pusher.failWith) return { ok: false, reason: pusher.failWith };
      return { ok: true, token: pusher.token };
    },
    onTokenChange(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    rotate(token) {
      pusher.token = token;
      for (const l of [...listeners]) l(token);
    },
  };
  return pusher;
}
