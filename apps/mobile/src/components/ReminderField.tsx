import { StyleSheet, Text, View } from "react-native";

import { DEFAULT_REMINDER_HOURS, MAX_REMINDER_HOURS, MIN_REMINDER_HOURS } from "../domain/checkins";
import type { PermissionState } from "../notifications/notifier";
import { colors, spacing, type } from "../theme";
import { Chip, TextField } from "./ds";

// The check-in reminder of a flight (ADR 035 decisions 7 to 11): on or off, and how many hours
// before departure. It is a choice of this phone and says so. Detour does not know the airline's
// rules, so there is no deadline and no link here, and Android may deliver the reminder late.

export const REMINDER_HOURS_PROBLEM = `${MIN_REMINDER_HOURS} to ${MAX_REMINDER_HOURS} whole hours`;

export function ReminderField({
  on,
  hours,
  onToggle,
  onHours,
  hoursProblem,
  canRemind,
  permission,
}: {
  on: boolean;
  /** The hours as typed. */
  hours: string;
  onToggle: () => void;
  onHours: (text: string) => void;
  hoursProblem: boolean;
  /** The flight has a start time and a departure time zone, so there is a moment to remind for. */
  canRemind: boolean;
  permission: PermissionState | null;
}) {
  const blocked = permission?.status === "denied";
  return (
    <View style={styles.group}>
      <Text style={styles.heading}>Check-in reminder</Text>
      <Chip
        label="Remind me to check in"
        icon="clock"
        selected={on}
        onPress={onToggle}
        accessibilityLabel={`Remind me to check in: ${on ? "on" : "off"}`}
        testID="leg-remind"
      />
      {on ? (
        <TextField
          label="Hours before departure"
          value={hours}
          onChangeText={(t) => onHours(t.replace(/[^0-9]/g, "").slice(0, 2))}
          keyboardType="number-pad"
          maxLength={2}
          placeholder={String(DEFAULT_REMINDER_HOURS)}
          error={hoursProblem ? REMINDER_HOURS_PROBLEM : undefined}
          testID="leg-remind-hours"
        />
      ) : null}
      {on && !canRemind ? (
        <Text style={styles.small} testID="leg-remind-needs">
          There is no reminder until the flight has a start time and a departure time zone.
        </Text>
      ) : null}
      {on && blocked ? (
        <Text style={styles.small} testID="leg-remind-blocked">
          {permission?.canAskAgain
            ? "Notifications are not allowed for Detour. Turn the reminder off and on again to be asked."
            : "Notifications are blocked for Detour. To get this reminder, allow them in Android settings: Apps, Detour, Notifications."}
        </Text>
      ) : null}
      <Text style={styles.small}>
        Kept on this phone only: Detour&apos;s server never sees it, and a trip you share does not
        carry it. Android may deliver it a few minutes late. Detour does not know your
        airline&apos;s check-in rules or links.
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  group: { gap: spacing.sm },
  heading: { ...type.label, color: colors.text },
  small: { ...type.caption, color: colors.muted },
});
