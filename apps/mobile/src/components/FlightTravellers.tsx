import type { TripMember } from "@detour/shared";
import { StyleSheet, Text, View } from "react-native";

import { personName } from "../domain/sharing";
import { ticked, toggleTraveller } from "../domain/flights";
import { colors, spacing, type } from "../theme";
import { Chip } from "./ds";

// "Who's on this flight" (ADR 037, owner decision 1): flight alerts go to the people ticked here.
// Everyone is ticked when a flight is added, so for a couple flying together it is the same as
// "every member"; untick the partner who flies on another day. Shown only on a shared trip.

export function FlightTravellers({
  members,
  travellers,
  onChange,
}: {
  members: TripMember[];
  /** The saved list; null means every member. */
  travellers: string[] | null;
  onChange: (travellers: string[] | null) => void;
}) {
  if (members.length < 2) return null;
  const ids = members.map((m) => m.person_id);
  const on = ticked(ids, travellers);
  return (
    <View style={styles.group}>
      <Text style={styles.heading}>Who&apos;s on this flight</Text>
      <View style={styles.chips}>
        {members.map((m) => (
          <Chip
            key={m.person_id}
            label={m.you ? "You" : personName(m.name)}
            icon={on.has(m.person_id) ? "check" : undefined}
            selected={on.has(m.person_id)}
            onPress={() => onChange(toggleTraveller(ids, travellers, m.person_id))}
            accessibilityLabel={`${m.you ? "You" : personName(m.name)}: ${
              on.has(m.person_id) ? "on this flight" : "not on this flight"
            }`}
            testID={`leg-traveller-${m.person_id}`}
          />
        ))}
      </View>
      <Text style={styles.small}>
        Flight alerts go to the people ticked here, if they switched alerts on in More.
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  group: { gap: spacing.sm },
  heading: { ...type.label, color: colors.text },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  small: { ...type.caption, color: colors.muted },
});
