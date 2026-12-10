import { type FlightStatusView, type Item } from "@detour/shared";
import { StyleSheet, Text, View } from "react-native";

import { useFlightStatus } from "../../data/flightStatus";
import { isOfflineError } from "../../api/unwrap";
import {
  INCIDENT_NOTE,
  NOT_KNOWN,
  PROBLEM_TEXT,
  STATUS_CHIP,
  arrivalLine,
  delayText,
  departureLine,
  describeRefreshError,
  pausedText,
  sourceLine,
  statusSentence,
} from "../../domain/flightStatus";
import { flightLabel } from "../../domain/flights";
import { colors, spacing, type } from "../../theme";
import { Badge, Button } from "../ds";

// The status of a flight under its row in the day list (ADR 036, step 4): a chip with the status
// word, the departure terminal and gate, the delay, where the values came from and when, and a
// Refresh button while the server says one would be made. Each value the provider did not give
// reads "not known yet". Reading it never waits on the provider; Refresh asks aviationstack once.

/** A flight can have a status only with its airline code, its number and a dated day: the same
 * condition the server checks (422 `flight_incomplete`). */
export function hasStatus(item: Item, day: { date: string | null }): boolean {
  return (
    item.type === "transport" &&
    item.transport?.mode === "flight" &&
    flightLabel(item.transport.flight) !== null &&
    day.date !== null
  );
}

export function FlightStatusBlock({ tripId, item }: { tripId: string; item: Item }) {
  const { resource, refresh, refreshing, refreshError } = useFlightStatus(tripId, item.id);
  const view = resource.data;
  if (!view) {
    // Nothing held yet: say so quietly once the first read failed, otherwise wait for it.
    if (resource.status !== "error") return null;
    return (
      <View style={styles.block} testID={`flight-status-${item.id}`}>
        <Text style={styles.problem}>
          {isOfflineError(resource.error)
            ? "Flight status is not available offline."
            : describeRefreshError(resource.error)}
        </Text>
      </View>
    );
  }
  // A copy saved on the phone and not read in this session may be out of date: no Refresh from it.
  const canRefresh = view.refreshable && !resource.offline && !resource.fromCache;
  return (
    <FlightStatusDetails
      id={item.id}
      view={view}
      canRefresh={canRefresh}
      refreshing={refreshing}
      refreshError={refreshError}
      onRefresh={refresh}
    />
  );
}

/** The status itself, from a view the server sent. Separate from the block so it is plain to test.
 * The values are one group for a screen reader, which hears them as a sentence; a problem, a
 * failed Refresh and the Refresh button are read on their own. */
export function FlightStatusDetails({
  id,
  view,
  canRefresh,
  refreshing,
  refreshError,
  onRefresh,
}: {
  id: string;
  view: FlightStatusView;
  canRefresh: boolean;
  refreshing: boolean;
  refreshError: unknown;
  onRefresh: () => void | Promise<void>;
}) {
  const snapshot = view.snapshot;
  const chip = snapshot
    ? STATUS_CHIP[snapshot.status]
    : {
        label: view.state === "not_yet_available" ? "Not found yet" : "Status not known yet",
        tone: "neutral" as const,
      };
  const delay = snapshot?.departure.delay_minutes ?? null;
  const source = sourceLine(view);
  const arrival = snapshot ? arrivalLine(snapshot) : null;
  const problem = view.provider_problem ? PROBLEM_TEXT[view.provider_problem] : null;
  const paused = view.budget_exhausted_until ? pausedText(view.budget_exhausted_until) : null;
  return (
    <View style={styles.block} testID={`flight-status-${id}`}>
      <View
        style={styles.values}
        accessible
        accessibilityLabel={statusSentence(view)}
        testID={`flight-status-values-${id}`}
      >
        <View style={styles.chips}>
          <Badge label={chip.label} tone={chip.tone} />
          {delay !== null && delay > 0 ? <Badge label={delayText(delay)} tone="warning" /> : null}
        </View>
        {snapshot ? (
          <>
            <Text style={styles.line}>{departureLine(snapshot)}</Text>
            {delay === null || delay <= 0 ? (
              <Text style={styles.line}>
                {delay === null ? `Delay ${NOT_KNOWN}` : delayText(delay)}
              </Text>
            ) : null}
            {arrival ? <Text style={styles.line}>{`Arrival: ${arrival}`}</Text> : null}
            {snapshot.status === "incident" ? (
              <Text style={styles.line}>{INCIDENT_NOTE}</Text>
            ) : null}
          </>
        ) : null}
        {source ? <Text style={styles.source}>{source}</Text> : null}
      </View>
      {problem ? <Text style={styles.problem}>{problem}</Text> : null}
      {paused ? <Text style={styles.problem}>{paused}</Text> : null}
      {refreshError ? (
        <Text style={styles.problem} accessibilityRole="alert">
          {describeRefreshError(refreshError)}
        </Text>
      ) : null}
      {canRefresh ? (
        <View style={styles.action}>
          <Button
            label={refreshing ? "Refreshing…" : "Refresh"}
            variant="secondary"
            size="sm"
            icon="refresh"
            loading={refreshing}
            onPress={() => void onRefresh()}
            accessibilityLabel="Refresh flight status"
            hint="Asks aviationstack once for this flight"
            testID={`flight-status-refresh-${id}`}
          />
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  block: { gap: spacing.xs, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs },
  values: { gap: spacing.xs },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, alignItems: "center" },
  line: { ...type.caption, color: colors.text },
  source: { ...type.caption, color: colors.muted },
  problem: { ...type.caption, color: colors.errorText },
  action: { alignItems: "flex-start" },
});
