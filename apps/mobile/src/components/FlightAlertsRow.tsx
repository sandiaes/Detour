import { useEffect } from "react";
import { StyleSheet, Text, View } from "react-native";

import { alertsDetail } from "../domain/pushAlerts";
import { useFlightAlerts } from "../notifications/AlertsProvider";
import { colors, layout, spacing, type } from "../theme";
import { Badge, ListRow, RowGroup } from "./ds";

// "Flight alerts on this phone" (ADR 037 decision 7): the one switch under More. The row is a
// switch; under it, what turning it on does and what leaves the phone, in words.

export function FlightAlertsRow() {
  const alerts = useFlightAlerts();
  const { view, load, turnOn, turnOff } = alerts;
  useEffect(() => {
    void load();
  }, [load]);

  const switchable = view.phase === "on" || view.phase === "off";
  const working = switchable && Boolean(view.working);
  const on = view.phase === "on";
  const problem = switchable ? view.problem : null;
  return (
    <View>
      <RowGroup>
        <ListRow
          icon="flight"
          title="Flight alerts on this phone"
          detail={alertsDetail(view)}
          role="checkbox"
          checked={on}
          disabled={!switchable || working}
          disabledLabel={null}
          trailing={<Badge label={on ? "On" : "Off"} tone={on ? "primary" : "neutral"} />}
          accessibilityLabel={`Flight alerts on this phone: ${on ? "on" : "off"}. ${alertsDetail(view)}`}
          onPress={() => void (on ? turnOff() : turnOn())}
          testID="more-flight-alerts"
        />
      </RowGroup>
      {problem ? (
        <Text style={styles.problem} testID="more-flight-alerts-problem">
          {problem}
        </Text>
      ) : null}
      <Text style={styles.note}>
        Detour tells you when the gate of a flight you added changes, when it is delayed by 15
        minutes or more, and when it is cancelled or diverted, from three hours before the
        departure. To do that it keeps this phone&apos;s Firebase address on its server and sends
        Google the flight number, the destination, the gate or delay, and which trip to open.
        Nothing is sent while this is off.
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  note: {
    ...type.caption,
    color: colors.muted,
    paddingHorizontal: layout.gutter,
    paddingTop: spacing.sm,
  },
  problem: {
    ...type.caption,
    color: colors.danger,
    paddingHorizontal: layout.gutter,
    paddingTop: spacing.sm,
  },
});
