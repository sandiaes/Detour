import type { ApiClient, TimezoneSuggestion } from "@detour/shared";
import { useEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { call } from "../api/unwrap";
import {
  FLIGHT_NUMBER_MAX,
  type ZoneProposal,
  cleanCode,
  flightProblems,
  sourceText,
} from "../domain/flights";
import { searchTimeZones, zoneCity } from "../domain/timeZones";
import { colors, spacing, type } from "../theme";
import { ChoiceRow, SelectField, TextField } from "./ds";

// The flight part of Add transport (ADR 035): the airline code and number, the two airports and
// the time zone at each end. Everything is typed and checked for its format only; nothing is
// looked up. A proposed zone is shown with where it came from and is saved only with the form, so
// the user has seen it; "Not set" leaves it out and the plan then says so.

export type ZoneState = {
  /** The zone saved with the flight; null when none. */
  zone: string | null;
  /** True once the user picked this end's zone (or it was saved before): a proposal then no
   * longer replaces it. */
  chosen: boolean;
};

type End = "departure" | "arrival";

/** The zone the server finds near a point, or null (none near, or the server cannot answer). */
export function useZoneNear(
  client: ApiClient | null,
  point: { lat: number; lon: number } | null,
): string | null {
  const [found, setFound] = useState<{ key: string; zone: string | null } | null>(null);
  const key = point ? `${point.lat},${point.lon}` : null;
  useEffect(() => {
    if (!client || !point || key === null) return;
    let cancelled = false;
    call<TimezoneSuggestion>(
      client.GET("/v1/timezones/suggest", {
        params: { query: { lat: point.lat, lon: point.lon } },
      }),
    )
      .then((s) => !cancelled && setFound({ key, zone: s.timezone }))
      .catch(() => !cancelled && setFound({ key, zone: null }));
    return () => {
      cancelled = true;
    };
    // The point is read through its key: a new object with the same numbers asks nothing new.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, key]);
  return key !== null && found?.key === key ? found.zone : null;
}

type Props = {
  carrier: string;
  number: string;
  fromAirport: string;
  toAirport: string;
  onCarrier: (v: string) => void;
  onNumber: (v: string) => void;
  onFromAirport: (v: string) => void;
  onToAirport: (v: string) => void;
  departure: ZoneState;
  arrival: ZoneState;
  /** What each end's zone would be without a choice of the user's, with its source. */
  departureProposal: ZoneProposal | null;
  arrivalProposal: ZoneProposal | null;
  onDeparture: (z: ZoneState) => void;
  onArrival: (z: ZoneState) => void;
};

export function FlightFields(p: Props) {
  const problems = flightProblems({
    carrier: p.carrier,
    number: p.number,
    fromAirport: p.fromAirport,
    toAirport: p.toAirport,
  });
  return (
    <View style={styles.group}>
      <Text style={styles.heading}>Flight</Text>
      <Text style={styles.small}>
        Detour checks only how these are written, not that the flight exists. All optional.
      </Text>
      <View style={styles.row}>
        <View style={styles.narrow}>
          <TextField
            label="Airline"
            value={p.carrier}
            onChangeText={(t) => p.onCarrier(cleanCode(t, 2))}
            autoCapitalize="characters"
            autoCorrect={false}
            maxLength={2}
            placeholder="TP"
            error={problems.carrier}
            testID="leg-carrier"
          />
        </View>
        <View style={styles.wide}>
          <TextField
            label="Flight number"
            value={p.number}
            onChangeText={(t) => p.onNumber(cleanCode(t, FLIGHT_NUMBER_MAX))}
            autoCapitalize="characters"
            autoCorrect={false}
            maxLength={FLIGHT_NUMBER_MAX}
            placeholder="1234"
            error={problems.number}
            testID="leg-number"
          />
        </View>
      </View>
      <View style={styles.row}>
        <View style={styles.half}>
          <TextField
            label="From airport"
            value={p.fromAirport}
            onChangeText={(t) => p.onFromAirport(cleanCode(t, 3))}
            autoCapitalize="characters"
            autoCorrect={false}
            maxLength={3}
            placeholder="LIS"
            error={problems.fromAirport}
            testID="leg-from-airport"
          />
        </View>
        <View style={styles.half}>
          <TextField
            label="To airport"
            value={p.toAirport}
            onChangeText={(t) => p.onToAirport(cleanCode(t, 3))}
            autoCapitalize="characters"
            autoCorrect={false}
            maxLength={3}
            placeholder="FCO"
            error={problems.toAirport}
            testID="leg-to-airport"
          />
        </View>
      </View>
      <ZoneField
        end="departure"
        state={p.departure}
        proposal={p.departureProposal}
        onChange={p.onDeparture}
      />
      <ZoneField
        end="arrival"
        state={p.arrival}
        proposal={p.arrivalProposal}
        onChange={p.onArrival}
      />
    </View>
  );
}

/** The zone effective for an end: the user's choice, else the proposal. */
export function effectiveZone(state: ZoneState, proposal: ZoneProposal | null): string | null {
  return state.chosen ? state.zone : (proposal?.zone ?? null);
}

function ZoneField({
  end,
  state,
  proposal,
  onChange,
}: {
  end: End;
  state: ZoneState;
  proposal: ZoneProposal | null;
  onChange: (z: ZoneState) => void;
}) {
  const [open, setOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState("");
  const zone = effectiveZone(state, proposal);
  const label = end === "departure" ? "Time zone at departure" : "Time zone at arrival";
  const id = end === "departure" ? "dep" : "arr";
  const proposed = !state.chosen && proposal !== null;
  const detail = zone
    ? proposed
      ? `Proposed ${sourceText(proposal.source)}`
      : "Chosen by you"
    : null;
  const hint = !zone
    ? "Not set: the plan shows the flight without time zones, and has no arrival time."
    : proposed
      ? "Check it: it is saved with the flight."
      : null;
  const pick = (value: string | null) => {
    onChange({ zone: value, chosen: true });
    setOpen(false);
    setSearching(false);
    setQuery("");
  };
  return (
    <View style={styles.zone}>
      <SelectField
        label={label}
        placeholder="Not set"
        value={zone ? `${zone} (${zoneCity(zone)} time)` : null}
        detail={detail}
        hint={hint}
        icon="clock"
        open={open}
        onToggle={() => setOpen(!open)}
        testID={`leg-${id}-zone`}
      >
        {proposal ? (
          <ChoiceRow
            title={proposal.zone}
            meta={`Proposed ${sourceText(proposal.source)}`}
            selected={zone === proposal.zone}
            onPress={() => pick(proposal.zone)}
            testID={`leg-${id}-zone-proposed`}
          />
        ) : null}
        <ChoiceRow
          title="Choose another time zone"
          meta="Search the list, like Rome or New York"
          icon="search"
          selected={false}
          onPress={() => {
            setOpen(false);
            setSearching(true);
          }}
          testID={`leg-${id}-zone-search`}
        />
        <ChoiceRow
          title="Not set"
          meta="No reminder or arrival time until a zone is set"
          selected={zone === null}
          onPress={() => pick(null)}
          testID={`leg-${id}-zone-none`}
        />
      </SelectField>
      {searching ? (
        <View style={styles.zoneSearch}>
          <TextField
            label={`${label}, search`}
            value={query}
            onChangeText={setQuery}
            autoCapitalize="none"
            autoCorrect={false}
            autoFocus
            testID={`leg-${id}-zone-query`}
          />
          {searchTimeZones(query).map((z) => (
            <ChoiceRow
              key={z}
              title={z}
              meta={`${zoneCity(z)} time`}
              selected={zone === z}
              onPress={() => pick(z)}
              testID={`leg-${id}-zone-${z}`}
            />
          ))}
          {query.trim() !== "" && searchTimeZones(query).length === 0 ? (
            <Text style={styles.small}>No time zone matches that.</Text>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  group: { gap: spacing.md },
  heading: { ...type.label, color: colors.text },
  small: { ...type.caption, color: colors.muted },
  row: { flexDirection: "row", gap: spacing.sm },
  narrow: { flex: 2 },
  wide: { flex: 3 },
  half: { flex: 1 },
  zone: { gap: spacing.sm },
  zoneSearch: { gap: spacing.sm },
});
