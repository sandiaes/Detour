import type {
  ApiClient,
  Day,
  Item,
  ItemCreate,
  ItemUpdate,
  Itinerary,
  Stay,
  Trip,
} from "@detour/shared";
import { useEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { useBackend } from "../api/BackendProvider";
import { call, callEmpty, describeError } from "../api/unwrap";
import {
  Button,
  Chip,
  ChoiceRow,
  CompactHeader,
  ConfirmSheet,
  EmptyState,
  ErrorState,
  KeyboardScrollView,
  LoadingState,
  Notice,
  SegmentedControl,
  SelectField,
  Sheet,
  TextField,
  TimeField,
} from "../components/ds";
import { DurationField } from "../components/ds/DurationField";
import {
  FlightFields,
  type ZoneState,
  effectiveZone,
  useZoneNear,
} from "../components/FlightFields";
import { FlightTravellers } from "../components/FlightTravellers";
import { ReminderField } from "../components/ReminderField";
import { keys } from "../data/actions";
import { ifMatch } from "../data/changes";
import { useData, useResource } from "../data/DataProvider";
import { DEFAULT_REMINDER_HOURS, parseReminderHours } from "../domain/checkins";
import { parseClock } from "../domain/clock";
import { HOME_AIRPORT, flightProblems, proposeZone } from "../domain/flights";
import { minutesOf } from "../domain/itinerary";
import { PAST_TRIP_NOTE, isReadOnly } from "../domain/trips";
import {
  MODE_ICON,
  MODE_LABEL,
  NOT_ENTERED,
  TRANSPORT_MODES,
  type TransportMode,
  isLeg,
  type LegClash,
  legClash,
  legPosition,
} from "../domain/transport";
import { type Route, useNavigation } from "../nav/Navigator";
import { useReminders } from "../notifications/RemindersProvider";
import { colors, layout, spacing, type, weight } from "../theme";
import { formatMinutes } from "../util/format";

type LegRoute = Extract<Route, { name: "transportLeg" }>;

/** One end of a leg: a name, and a point when it was picked from the trip. */
export type End = { name: string; lat: number | null; lon: number | null };

type Option = End & { key: string; group: string };

const NOTE_MAX = 500;
const NAME_MAX = 120;

/** What the From and To lists offer, in this order: the trip's cities (its destination when it has
 * one city), its stays, then the day's stops, each once by name. */
export function endOptions(trip: Trip, day: Day | undefined, stays: Stay[]): Option[] {
  const out: Option[] = [];
  const seen = new Set<string>();
  const add = (group: string, name: string, lat: number | null, lon: number | null) => {
    const key = `${group}:${name.toLowerCase()}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ key, group, name, lat, lon });
  };
  // Cities first, then stays, then the day's stops (owner, 2026-11-16); "Type a name" comes last.
  for (const s of trip.stops ?? []) add("Cities of the trip", s.name, s.lat, s.lon);
  if (!trip.stops?.length) {
    add("Cities of the trip", trip.destination.name, trip.destination.lat, trip.destination.lon);
  }
  for (const s of stays) add("Where you're staying", s.name, s.lat, s.lon);
  for (const item of day?.items ?? []) {
    if (item.type === "transport" || item.lat === null || item.lon === null) continue;
    add("Stops of this day", item.display_name, item.lat, item.lon);
  }
  return out;
}

/** The leg being changed, with its day; null when adding one or when it is gone. */
function findLeg(days: Day[] | undefined, itemId: string | undefined) {
  if (!itemId) return null;
  for (const d of days ?? []) {
    const found = d.items.find((i) => i.id === itemId);
    if (found) return { day: d, item: found };
  }
  return null;
}

/** Minutes from a start and an arrival time; an arrival earlier than the start is the next day. */
export function lengthFromArrival(start: string, arrival: string): number | null {
  const a = minutesOf(start);
  const b = minutesOf(arrival);
  if (a === null || b === null || a === b) return null;
  return b > a ? b - a : 24 * 60 - a + b;
}

/**
 * Add or change a transport leg (ADR 032): how the user travelled, entered by hand. Nothing here
 * is computed or looked up; a length not entered stays unknown. No price, operator or booking.
 */
export function TransportLegScreen({ route }: { route: LegRoute }) {
  const nav = useNavigation();
  const { state } = useBackend();
  const data = useData();
  const client = state.phase === "ready" ? state.connection.client : null;
  const trips = useResource<Trip[]>(keys.trips, (c) => call(c.GET("/v1/trips")));
  const trip = trips.data?.find((t) => t.id === route.tripId);
  const itinerary = useResource<Itinerary>(keys.itinerary(route.itineraryId), (c) =>
    call(
      c.GET("/v1/itineraries/{itinerary_id}", {
        params: { path: { itinerary_id: route.itineraryId } },
      }),
    ),
  );
  const stays = useResource<Stay[]>(keys.stays(route.tripId), (c) =>
    call(c.GET("/v1/trips/{trip_id}/stays", { params: { path: { trip_id: route.tripId } } })),
  );
  const existing = findLeg(itinerary.data?.days, route.itemId);

  if (!trip || !itinerary.data) {
    return (
      <View style={styles.fill}>
        <CompactHeader title="Transport" onBack={nav.back} />
        {itinerary.error || trips.error ? (
          <ErrorState
            text={describeError(itinerary.error ?? trips.error)}
            onRetry={itinerary.refresh}
          />
        ) : (
          <LoadingState text="Loading the plan…" />
        )}
      </View>
    );
  }
  if (route.itemId && (!existing || !isLeg(existing.item))) {
    return (
      <View style={styles.fill}>
        <CompactHeader title="Transport" onBack={nav.back} />
        <ErrorState text="This transport leg is no longer in the plan." />
      </View>
    );
  }
  if (isReadOnly(trip)) {
    // A past trip is read-only (ADR 006, amendment of 2026-11-17): the leg is shown, not edited.
    const leg = existing?.item;
    return (
      <View style={styles.fill}>
        <CompactHeader title="Transport" subtitle={trip.title} onBack={nav.back} />
        <EmptyState
          title={leg?.display_name ?? "Transport"}
          text={PAST_TRIP_NOTE}
          action={{ label: "Back", onPress: nav.back }}
        />
      </View>
    );
  }
  return (
    <LegForm
      key={route.itemId ?? "new"}
      route={route}
      trip={trip}
      days={itinerary.data.days}
      version={itinerary.data.version}
      stays={stays.data ?? []}
      existing={existing}
      onDone={() => {
        data.invalidate(keys.itinerary(route.itineraryId));
        data.invalidate(keys.itineraries(route.tripId));
        nav.back();
      }}
      client={client}
    />
  );
}

function LegForm({
  route,
  trip,
  days,
  version,
  stays,
  existing,
  onDone,
  client,
}: {
  route: LegRoute;
  trip: Trip;
  days: Day[];
  /** The plan version read, sent so a change made after someone else's is refused (ADR 034). */
  version: number;
  stays: Stay[];
  existing: { day: Day; item: Item } | null;
  onDone: () => void;
  client: ApiClient | null;
}) {
  const nav = useNavigation();
  const leg = existing && isLeg(existing.item) ? existing.item : null;
  const sorted = [...days].sort((a, b) => a.day_index - b.day_index);
  const firstDay = existing?.day.day_index ?? route.day ?? sorted[0]?.day_index ?? 1;
  const [mode, setMode] = useState<TransportMode>(leg?.transport.mode ?? "train");
  const [dayIndex, setDayIndex] = useState(firstDay);
  const day = sorted.find((d) => d.day_index === dayIndex);
  const options = endOptions(trip, day, stays);
  const [from, setFrom] = useState<End | null>(
    leg
      ? {
          name: leg.transport.from_name,
          lat: leg.transport.from_lat ?? null,
          lon: leg.transport.from_lon ?? null,
        }
      : null,
  );
  const [to, setTo] = useState<End | null>(
    leg
      ? {
          name: leg.transport.to_name,
          lat: leg.transport.to_lat ?? null,
          lon: leg.transport.to_lon ?? null,
        }
      : null,
  );
  const [open, setOpen] = useState<"mode" | "day" | "from" | "to" | null>(null);
  const [typing, setTyping] = useState<"from" | "to" | null>(null);
  const [typed, setTyped] = useState("");
  const [start, setStart] = useState(leg?.start_time?.slice(0, 5) ?? "");
  const flightIn = leg?.transport.flight ?? null;
  // A flight is entered by its arrival time, as a ticket shows it; the server works out the length.
  const [lengthBy, setLengthBy] = useState<"length" | "arrival">(
    flightIn?.arrival_time ? "arrival" : "length",
  );
  const [minutes, setMinutes] = useState<number | null>(leg?.duration_minutes ?? null);
  const [lengthValid, setLengthValid] = useState(true);
  const [arrival, setArrival] = useState(flightIn?.arrival_time?.slice(0, 5) ?? "");
  // The flight (ADR 035): typed codes and a time zone at each end.
  const [carrier, setCarrier] = useState(flightIn?.carrier ?? "");
  const [number, setNumber] = useState(flightIn?.number ?? "");
  // Who is on the flight (ADR 037): null is every member of the trip.
  const [travellers, setTravellers] = useState<string[] | null>(flightIn?.travellers ?? null);
  const [fromAirport, setFromAirport] = useState(flightIn?.from_airport ?? "");
  const [toAirport, setToAirport] = useState(flightIn?.to_airport ?? "");
  const [departureZone, setDepartureZone] = useState<ZoneState>({
    zone: flightIn?.departure_tz ?? null,
    chosen: Boolean(flightIn?.departure_tz),
  });
  const [arrivalZone, setArrivalZone] = useState<ZoneState>({
    zone: flightIn?.arrival_tz ?? null,
    chosen: Boolean(flightIn?.arrival_tz),
  });
  const multiCity = (trip.stops?.length ?? 0) > 1;
  const [journey, setJourney] = useState(leg?.transport.is_journey ?? false);
  const [note, setNote] = useState(leg?.transport.note ?? "");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  // The check-in reminder (ADR 035): this phone's choice for the flight, on at 48 h unless changed.
  const reminders = useReminders();
  const [remind, setRemind] = useState(true);
  const [remindHours, setRemindHours] = useState(String(DEFAULT_REMINDER_HOURS));
  // Asking for the notification permission, after saying why (decision 11).
  const [asking, setAsking] = useState<{ then: "save" | "stay"; shift?: number } | null>(null);
  // Said after saving, before leaving the form.
  const [afterSave, setAfterSave] = useState<string | null>(null);
  const legId = leg?.id;
  const { store: reminderStore } = reminders;
  useEffect(() => {
    if (!legId) return;
    let cancelled = false;
    void reminderStore.get(legId).then(
      (saved) => {
        if (cancelled || !saved) return;
        setRemind(saved.hours !== null);
        if (saved.hours !== null) setRemindHours(String(saved.hours));
      },
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [legId, reminderStore]);

  const isFlight = mode === "flight";
  const startClock = parseClock(start);
  const startOk = start.trim() === "" || startClock !== null;

  // Zones of a flight: proposed in the order of ADR 035 decision 4, saved only with the form.
  const fromPoint = useZoneNear(
    client,
    isFlight && from && from.lat !== null && from.lon !== null
      ? { lat: from.lat, lon: from.lon }
      : null,
  );
  const toPoint = useZoneNear(
    client,
    isFlight && to && to.lat !== null && to.lon !== null ? { lat: to.lat, lon: to.lon } : null,
  );
  const cityAt = {
    lat: day?.base_city_lat ?? trip.destination.lat,
    lon: day?.base_city_lon ?? trip.destination.lon,
  };
  const cityZone = useZoneNear(client, isFlight ? cityAt : null);
  const departureProposal = isFlight
    ? proposeZone({
        airport: fromAirport,
        pointZone: fromPoint && from ? { zone: fromPoint, name: from.name } : null,
        cityZone: cityZone
          ? { zone: cityZone, name: day?.base_city_name ?? trip.destination.name }
          : null,
      })
    : null;
  // The arrival end has no "city that day": where the flight lands is not where the user was.
  const arrivalProposal = isFlight
    ? proposeZone({
        airport: toAirport,
        pointZone: toPoint && to ? { zone: toPoint, name: to.name } : null,
        cityZone: null,
      })
    : null;
  const departureTz = isFlight ? effectiveZone(departureZone, departureProposal) : null;
  const arrivalTz = isFlight ? effectiveZone(arrivalZone, arrivalProposal) : null;
  const flightOk =
    !isFlight ||
    Object.keys(flightProblems({ carrier, number, fromAirport, toAirport })).length === 0;
  const hoursParsed = parseReminderHours(remindHours);
  const remindOk = !isFlight || !remind || hoursParsed !== null;
  // A reminder needs a moment to remind for: the start time and the departure zone.
  const canRemind = isFlight && startClock !== null && departureTz !== null;

  // A flight's arrival time is local at the arrival airport: only the server can turn it into a
  // length (it holds the time-zone data), so the phone does not.
  const flightArrival = isFlight && lengthBy === "arrival";
  const arrivalClock = parseClock(arrival);
  const fromArrival =
    !isFlight && lengthBy === "arrival" && startClock && arrivalClock
      ? lengthFromArrival(startClock, arrivalClock)
      : null;
  const length = flightArrival ? null : lengthBy === "arrival" ? fromArrival : minutes;
  const arrivalProblem =
    lengthBy === "arrival" && arrival.trim() !== ""
      ? !startClock
        ? "set the start time first"
        : arrivalClock === null
          ? "use hours and minutes, like 11:42"
          : flightArrival
            ? !departureTz || !arrivalTz
              ? "set both time zones first, or enter the length"
              : null
            : fromArrival === null
              ? "the arrival is the same as the start"
              : null
      : null;
  const arrivalGiven = flightArrival && arrivalClock !== null && arrivalProblem === null;
  const ready =
    from !== null &&
    to !== null &&
    startOk &&
    flightOk &&
    remindOk &&
    (lengthBy === "length" ? lengthValid : arrivalProblem === null) &&
    !busy &&
    client !== null;

  const choose = (which: "from" | "to", end: End) => {
    if (which === "from") setFrom(end);
    else setTo(end);
    setOpen(null);
  };

  // Where the leg goes (after its From stop, else first for a journey, else by time, else last)
  // and what its times run into (owner, 2026-11-16). A changed leg is placed again only when its
  // day, From, start or journey mark changed, so a leg the user left alone stays where it is.
  const moved =
    !leg ||
    !existing ||
    dayIndex !== existing.day.day_index ||
    from?.name !== leg.transport.from_name ||
    (from?.lat ?? null) !== (leg.transport.from_lat ?? null) ||
    (startClock ?? null) !== (leg.start_time?.slice(0, 5) ?? null) ||
    journey !== leg.transport.is_journey;
  const position =
    moved || !leg || !existing
      ? legPosition(day, { from, start: startClock, journey }, leg?.id)
      : existing.day.items.findIndex((i) => i.id === leg.id) + 1;
  // What the leg runs into. A flight's end on the plan is its arrival clock time (ADR 035): known
  // here from a typed arrival time. A flight entered by length between two different zones ends
  // at a time only the server can work out, so the server's refusal of an overlap is shown instead.
  const startMinute = minutesOf(startClock);
  const planMinutes = !isFlight
    ? length
    : arrivalGiven
      ? startMinute === null || arrivalClock === null
        ? null
        : (minutesOf(arrivalClock) as number) > startMinute
          ? (minutesOf(arrivalClock) as number) - startMinute
          : 24 * 60 - startMinute // lands on another local date or earlier: the rest of the day
      : departureTz === arrivalTz || !departureTz || !arrivalTz
        ? length
        : undefined;
  const clash: LegClash =
    planMinutes === undefined
      ? { kind: "none" }
      : legClash(day, position, { start: startClock, minutes: planMinutes }, leg?.id);
  const [shifting, setShifting] = useState(false);

  // Turning the reminder on after notifications were refused asks again, if Android still allows.
  const turnReminder = () => {
    const next = !remind;
    setRemind(next);
    const p = reminders.permission;
    if (next && p?.status === "denied" && p.canAskAgain) setAsking({ then: "stay" });
  };

  const answerAsk = async (allow: boolean) => {
    const pending = asking;
    setAsking(null);
    if (!pending) return;
    const result = allow ? await reminders.requestPermission().catch(() => null) : null;
    const granted = result?.status === "granted";
    if (pending.then === "stay") {
      if (!granted) setRemind(false);
      return;
    }
    void save(pending.shift, granted ? "granted" : "refused");
  };

  const attempt = () => {
    setProblem(null);
    if (clash.kind === "earlier") {
      setProblem(
        `It leaves before ${clash.name} ends at ${clash.end}. Change the start time, or that stop's time.`,
      );
    } else if (clash.kind === "midnight") {
      setProblem(
        `Moving the later stops ${formatMinutes(clash.minutes)} back would take ${clash.name} past midnight. Change the times.`,
      );
    } else if (clash.kind === "later") {
      setShifting(true);
    } else {
      void save();
    }
  };

  const save = async (shift?: number, permission?: "granted" | "refused") => {
    if (!ready || !from || !to || !client) return;
    // A reminder that is on needs the notification permission: ask once, after saying why.
    const wantsReminder = isFlight && remind && hoursParsed !== null;
    if (wantsReminder && canRemind && permission === undefined) {
      const now = await reminders.refreshPermission().catch(() => null);
      if (now?.status === "undetermined") {
        setShifting(false);
        setAsking({ then: "save", ...(shift ? { shift } : {}) });
        return;
      }
    }
    // Refused: the flight is saved with its reminder off.
    const hours = isFlight
      ? wantsReminder && permission !== "refused"
        ? hoursParsed
        : null
      : null;
    setBusy(true);
    setProblem(null);
    const transport: ItemCreate["transport"] = {
      mode,
      from_name: from.name,
      from_lat: from.lat,
      from_lon: from.lon,
      to_name: to.name,
      to_lat: to.lat,
      to_lon: to.lon,
      is_journey: journey,
      note: note.trim() ? note.trim() : null,
      ...(isFlight
        ? {
            flight: {
              carrier: carrier || null,
              number: number || null,
              from_airport: fromAirport || null,
              to_airport: toAirport || null,
              departure_tz: departureTz,
              arrival_tz: arrivalTz,
              // The server works the length out from it (and ignores it when a length is sent).
              arrival_time: arrivalGiven && arrivalClock ? `${arrivalClock}:00` : null,
              // No list means every member of the trip, and a saved flight replaces the old one.
              ...(travellers ? { travellers } : {}),
            },
          }
        : {}),
    };
    const startTime = startClock ? `${startClock}:00` : null;
    // Sent unless the server is to work it out from the arrival time.
    const lengthBody = arrivalGiven ? {} : { duration_minutes: length };
    try {
      let saved: Item | undefined;
      if (leg && existing) {
        const body: ItemUpdate = {
          transport,
          start_time: startTime,
          ...lengthBody,
        };
        if (dayIndex !== existing.day.day_index) body.day_index = dayIndex;
        if (moved) body.position = position;
        if (shift) body.shift_later_minutes = shift;
        saved = await call(
          client.PATCH("/v1/items/{item_id}", {
            params: { path: { item_id: leg.id }, header: ifMatch(version) },
            body,
          }),
        );
      } else {
        const body: ItemCreate = {
          type: "transport",
          transport,
          start_time: startTime,
          ...lengthBody,
          locked: true,
          position,
          ...(shift ? { shift_later_minutes: shift } : {}),
        };
        saved = await call(
          client.POST("/v1/itineraries/{itinerary_id}/days/{day_index}/items", {
            params: {
              path: { itinerary_id: route.itineraryId, day_index: dayIndex },
              header: ifMatch(version),
            },
            body,
          }),
        );
      }
      setShifting(false);
      // The reminder is this phone's: kept here, never sent to the server (decision 8).
      const itemId = leg?.id ?? saved?.id;
      if (itemId) {
        if (isFlight) await reminders.setReminder(itemId, trip.id, hours).catch(() => undefined);
        else await reminders.forgetReminder(itemId).catch(() => undefined);
      }
      const notice = reminderNotice({
        refused: permission === "refused" && wantsReminder,
        hours,
        departureAt: saved?.transport?.flight?.departure_at ?? null,
        nowMs: reminders.now(),
      });
      if (notice) setAfterSave(notice);
      else onDone();
    } catch (e) {
      setShifting(false);
      setProblem(describeError(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!leg || !client) return;
    setBusy(true);
    try {
      await callEmpty(
        client.DELETE("/v1/items/{item_id}", {
          params: { path: { item_id: leg.id }, header: ifMatch(version) },
        }),
      );
      setRemoving(false);
      await reminders.forgetReminder(leg.id).catch(() => undefined);
      onDone();
    } catch (e) {
      setRemoving(false);
      setProblem(describeError(e));
    } finally {
      setBusy(false);
    }
  };

  const endField = (which: "from" | "to", label: string, value: End | null) => (
    <View style={styles.block}>
      <SelectField
        label={label}
        placeholder="Choose a stop or a city, or type a name"
        value={value?.name ?? null}
        detail={value && value.lat === null ? "Typed by you" : null}
        icon="pin"
        open={open === which}
        onToggle={() => {
          setOpen(open === which ? null : which);
          setTyping(null);
        }}
        testID={`leg-${which}`}
      >
        {options.map((o) => (
          <ChoiceRow
            key={o.key}
            title={o.name}
            meta={o.group}
            selected={value?.name === o.name && value.lat === o.lat}
            onPress={() => choose(which, { name: o.name, lat: o.lat, lon: o.lon })}
            testID={`leg-${which}-${o.key}`}
          />
        ))}
        <ChoiceRow
          title="Type a name"
          meta="A station, an airport, a port: no point on the map"
          icon="note"
          selected={false}
          onPress={() => {
            setOpen(null);
            setTyping(which);
            setTyped(value?.lat === null ? value.name : "");
          }}
          testID={`leg-${which}-type`}
        />
      </SelectField>
      {typing === which ? (
        <View style={styles.typedRow}>
          <View style={styles.typedField}>
            <TextField
              label={`${label}, typed`}
              value={typed}
              onChangeText={(t) => setTyped(t.slice(0, NAME_MAX))}
              testID={`leg-${which}-name`}
              autoFocus
            />
          </View>
          <Button
            label="Use"
            variant="secondary"
            size="sm"
            disabled={!typed.trim()}
            onPress={() => {
              choose(which, { name: typed.trim(), lat: null, lon: null });
              setTyping(null);
            }}
            testID={`leg-${which}-use`}
          />
        </View>
      ) : null}
    </View>
  );

  return (
    <KeyboardScrollView contentContainerStyle={styles.content}>
      <CompactHeader
        title={leg ? "Change transport" : "Add transport"}
        subtitle={trip.title}
        onBack={nav.back}
      />
      <Text style={styles.lead}>
        How you travel or travelled, as you enter it. Detour does not look up timetables: a length
        you leave out stays unknown.
      </Text>
      <View style={styles.pad}>
        <SelectField
          label="How"
          placeholder="Choose"
          value={MODE_LABEL[mode]}
          icon={MODE_ICON[mode]}
          open={open === "mode"}
          onToggle={() => setOpen(open === "mode" ? null : "mode")}
          testID="leg-mode"
        >
          {TRANSPORT_MODES.map((m) => (
            <ChoiceRow
              key={m}
              title={MODE_LABEL[m]}
              icon={MODE_ICON[m]}
              selected={m === mode}
              onPress={() => {
                setMode(m);
                setOpen(null);
                if (m === "flight" && !leg && !fromAirport && !toAirport) {
                  // The home airport (ADR 035 decision 4a): where a flight leaves from, or on the
                  // trip's last day, where it lands. The user can type over it.
                  if (dayIndex === sorted[sorted.length - 1]?.day_index && sorted.length > 1) {
                    setToAirport(HOME_AIRPORT.code);
                  } else {
                    setFromAirport(HOME_AIRPORT.code);
                  }
                  setLengthBy("arrival");
                }
              }}
              testID={`leg-mode-${m}`}
            />
          ))}
        </SelectField>

        {endField("from", "From", from)}
        {endField("to", "To", to)}

        {isFlight ? (
          <FlightFields
            carrier={carrier}
            number={number}
            fromAirport={fromAirport}
            toAirport={toAirport}
            onCarrier={setCarrier}
            onNumber={setNumber}
            onFromAirport={setFromAirport}
            onToAirport={setToAirport}
            departure={departureZone}
            arrival={arrivalZone}
            departureProposal={departureProposal}
            arrivalProposal={arrivalProposal}
            onDeparture={setDepartureZone}
            onArrival={setArrivalZone}
          />
        ) : null}
        {isFlight ? (
          <FlightTravellers
            members={trip.members ?? []}
            travellers={travellers}
            onChange={setTravellers}
          />
        ) : null}

        <SelectField
          label="Day"
          placeholder="Choose a day"
          value={`Day ${dayIndex}`}
          detail={day?.base_city_name ?? null}
          icon="calendar"
          open={open === "day"}
          onToggle={() => setOpen(open === "day" ? null : "day")}
          testID="leg-day"
        >
          {sorted.map((d) => (
            <ChoiceRow
              key={d.id}
              title={`Day ${d.day_index}`}
              meta={d.base_city_name ?? undefined}
              selected={d.day_index === dayIndex}
              onPress={() => {
                setDayIndex(d.day_index);
                setOpen(null);
              }}
              testID={`leg-day-${d.day_index}`}
            />
          ))}
        </SelectField>

        <TimeField
          label="Leaves at"
          value={start}
          onChange={setStart}
          hint={
            isFlight
              ? "Optional. Local time at the departure airport, 24-hour, like 10:05."
              : "Optional. 24-hour, like 10:12."
          }
          testID="leg-start"
        />

        <SegmentedControl<"length" | "arrival">
          items={[
            { key: "length", label: "How long" },
            { key: "arrival", label: "Arrives at" },
          ]}
          value={lengthBy}
          onChange={setLengthBy}
          testID="leg-length-by"
        />
        {lengthBy === "length" ? (
          <View style={styles.lengthRow}>
            <View style={styles.typedField}>
              <DurationField
                label="How long"
                minutes={minutes}
                onChange={setMinutes}
                onValidity={setLengthValid}
                testID="leg-length"
              />
            </View>
            <Chip
              label="Not known"
              selected={minutes === null}
              onPress={() => {
                setMinutes(null);
                setLengthValid(true);
              }}
              testID="leg-length-unknown"
            />
          </View>
        ) : (
          <TimeField
            label="Arrives at"
            value={arrival}
            onChange={setArrival}
            hint={
              isFlight
                ? "Local time at the arrival airport. Needs both time zones."
                : "An arrival before the start is the next day."
            }
            error={arrivalProblem}
            testID="leg-arrival"
          />
        )}
        <Text style={styles.small} testID="leg-length-said">
          {arrivalGiven
            ? "Length: worked out from the arrival time when you save"
            : length === null
              ? `Length: ${NOT_ENTERED}`
              : `Length: ${formatMinutes(length)}`}
        </Text>

        {isFlight ? (
          <ReminderField
            on={remind}
            hours={remindHours}
            onToggle={turnReminder}
            onHours={setRemindHours}
            hoursProblem={!remindOk}
            canRemind={canRemind}
            permission={reminders.permission}
          />
        ) : null}

        {multiCity || journey ? (
          <Chip
            label="Journey between cities"
            icon="route"
            selected={journey}
            onPress={() => setJourney((j) => !j)}
            accessibilityLabel="Journey between cities: shown as the day's journey to its city"
            testID="leg-journey"
          />
        ) : null}

        <TextField
          label="Note"
          value={note}
          onChangeText={(t) => setNote(t.slice(0, NOTE_MAX))}
          multiline
          hint="Optional: a platform, a coach, a seat. A ticket belongs in Documents."
          testID="leg-note"
        />

        {problem ? <Notice tone="error">{problem}</Notice> : null}

        <Button
          label={leg ? "Save changes" : "Add transport"}
          fill
          loading={busy}
          disabled={!ready}
          onPress={attempt}
          testID="leg-save"
        />
        <Button label="Cancel" variant="secondary" fill onPress={nav.back} />
        {leg && existing ? (
          // A ticket or booking for this leg stays on the phone (ADR 023), linked by day and name.
          <Button
            label="Attach a document"
            variant="secondary"
            icon="document"
            fill
            onPress={() =>
              nav.push({
                name: "documentForm",
                tripId: trip.id,
                link: { kind: "leg", day: existing.day.day_index, name: leg.display_name },
                category: "transport",
              })
            }
            testID="leg-document"
          />
        ) : null}
        {leg ? (
          <Button
            label="Remove this transport"
            variant="ghost"
            tone="danger"
            onPress={() => setRemoving(true)}
            testID="leg-remove"
          />
        ) : null}
      </View>

      <ConfirmSheet
        visible={shifting && clash.kind === "later"}
        title="Move the later stops?"
        message={
          clash.kind === "later"
            ? `This ${MODE_LABEL[mode].toLowerCase()} runs until after ${clash.name} starts at ${clash.start}. Move ${clash.count === 1 ? "it" : `the ${clash.count} stops after it`} on day ${dayIndex} ${formatMinutes(clash.minutes)} later? Their order and lengths stay the same.`
            : ""
        }
        confirmLabel={
          clash.kind === "later"
            ? `Move ${clash.count === 1 ? "it" : "them"} ${formatMinutes(clash.minutes)} later`
            : "Move them"
        }
        cancelLabel="Change the times"
        busy={busy}
        onConfirm={() => void save(clash.kind === "later" ? clash.minutes : undefined)}
        onCancel={() => setShifting(false)}
      />
      <ConfirmSheet
        visible={asking !== null}
        title="Allow notifications?"
        message={`Detour needs permission to show notifications so it can remind you to check in, ${hoursParsed ?? DEFAULT_REMINDER_HOURS} h before departure.`}
        confirmLabel="Allow notifications"
        cancelLabel={asking?.then === "stay" ? "Not now" : "Save without a reminder"}
        destructive={false}
        busy={busy}
        onConfirm={() => void answerAsk(true)}
        onCancel={() => void answerAsk(false)}
        confirmTestID="leg-remind-allow"
      />
      <Sheet visible={afterSave !== null} title="Check-in reminder" onClose={onDone}>
        <Text style={styles.sheetText} testID="leg-remind-notice">
          {afterSave}
        </Text>
        <Button label="OK" fill onPress={onDone} testID="leg-remind-ok" />
      </Sheet>
      <ConfirmSheet
        visible={removing}
        title="Remove this transport?"
        message={`${leg?.display_name ?? "It"} leaves the plan. Your stops stay as they are.`}
        confirmLabel="Yes, remove it"
        cancelLabel="Keep it"
        busy={busy}
        onConfirm={() => void remove()}
        onCancel={() => setRemoving(false)}
      />
    </KeyboardScrollView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  content: { paddingBottom: spacing.xxl, gap: layout.block },
  pad: { paddingHorizontal: layout.gutter, gap: spacing.md },
  lead: { ...type.label, color: colors.muted, paddingHorizontal: layout.gutter },
  label: { ...type.label, fontWeight: weight.semibold, color: colors.text },
  small: { ...type.caption, color: colors.muted },
  block: { gap: spacing.sm },
  typedRow: { flexDirection: "row", alignItems: "flex-end", gap: spacing.sm },
  typedField: { flex: 1 },
  lengthRow: { flexDirection: "row", alignItems: "flex-end", gap: spacing.sm },
  sheetText: { ...type.body, color: colors.text },
});

/** What is said after saving a flight, before leaving the form, or null when there is nothing to
 * say: the permission was refused, or the reminder's time had already passed (ADR 035 decision 7:
 * a flight less than the reminder's hours away gets none). */
export function reminderNotice(input: {
  refused: boolean;
  hours: number | null;
  departureAt: string | null;
  nowMs: number;
}): string | null {
  if (input.refused) {
    return "Notifications are not allowed for Detour, so this flight has no check-in reminder. To get one, allow notifications for Detour in Android's settings, then turn the reminder on here.";
  }
  if (input.hours !== null && input.departureAt) {
    const at = Date.parse(input.departureAt);
    if (!Number.isNaN(at) && at - input.hours * 3_600_000 <= input.nowMs) {
      return `This flight leaves in less than ${input.hours} h, so the reminder time has already passed and none was set.`;
    }
  }
  return null;
}
