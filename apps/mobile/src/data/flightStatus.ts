import type { FlightStatusView } from "@detour/shared";
import { useCallback, useEffect, useRef, useState } from "react";

import { useBackend } from "../api/BackendProvider";
import { NetworkError, call } from "../api/unwrap";
import { type Resource, useResource } from "./DataProvider";

// The status of one flight leg (ADR 036, step 4). A read answers from the server's cache at once
// and never waits on the provider; "Refresh now" asks the provider once. Both are saved on the
// phone like every read, so the last status is still there offline.

export const flightStatusKey = (tripId: string, itemId: string) =>
  `flightStatus:${tripId}:${itemId}`;

export type FlightStatusHook = {
  resource: Omit<Resource<FlightStatusView>, "setData">;
  /** Ask the provider once. Resolves when done; a failure is in `refreshError`. */
  refresh: () => Promise<void>;
  refreshing: boolean;
  /** What went wrong with the last Refresh; cleared when the next one starts. */
  refreshError: unknown;
};

export function useFlightStatus(tripId: string, itemId: string): FlightStatusHook {
  const { state } = useBackend();
  const client = state.phase === "ready" ? state.connection.client : null;
  const {
    setData,
    refresh: reread,
    ...resource
  } = useResource<FlightStatusView>(flightStatusKey(tripId, itemId), (c) =>
    call(
      c.GET("/v1/trips/{trip_id}/flights/{item_id}/status", {
        params: { path: { trip_id: tripId, item_id: itemId } },
      }),
    ),
  );
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState<unknown>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    if (!client) {
      setRefreshError(new NetworkError("The server is not connected yet."));
      return;
    }
    setRefreshing(true);
    setRefreshError(null);
    try {
      const view = await call(
        client.POST("/v1/trips/{trip_id}/flights/{item_id}/status/refresh", {
          params: { path: { trip_id: tripId, item_id: itemId } },
        }),
      );
      if (mounted.current) setData(view);
    } catch (error) {
      if (!mounted.current) return;
      setRefreshError(error);
      // Read again, so what the server now knows (the provider is paused, the budget is spent)
      // shows beside the message.
      reread();
    } finally {
      if (mounted.current) setRefreshing(false);
    }
  }, [client, tripId, itemId, setData, reread]);

  return {
    resource: { ...resource, refresh: reread },
    refresh,
    refreshing,
    refreshError,
  };
}
