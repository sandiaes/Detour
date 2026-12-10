import type { ClientConfig, Day, Item, Stay } from "@detour/shared";
import { type ComponentRef, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { ScrollView, StyleSheet, Text, View } from "react-native";

import {
  type DayRow,
  STOP_KIND_LABEL,
  buildDayRows,
  confidenceLabel,
  dayTotals,
  isEatKind,
  modeLabel,
  stopKind,
  transportPoint,
} from "../../domain/itinerary";
import {
  border,
  colors,
  layout,
  radius,
  shadow,
  size as sizes,
  spacing,
  touchSlop,
  type,
  weight,
} from "../../theme";
import {
  formatClock,
  formatDate,
  formatMeters,
  formatMinutes,
  formatSeconds,
  pluralise,
} from "../../util/format";
import {
  MODE_ICON,
  MODE_LABEL,
  isLeg,
  journeyLeg,
  legLine,
  legSentence,
} from "../../domain/transport";
import { EmptyState, FocusPressable, Icon, KindIcon, StopMark } from "../ds";
import { OfflineMap } from "../OfflineMap";
import { FlightStatusBlock, hasStatus } from "./FlightStatus";
import { ItineraryMap } from "../ItineraryMap";

// One day of a plan (ADR 021, step 3): a day selector, the day's stops in time order, and the map.
// The list and the map share one selection: choosing a stop in either highlights it in both.

export function dayTitle(day: Day): string {
  return day.date
    ? `Day ${day.day_index} · ${formatDate(day.date, false)}`
    : `Day ${day.day_index}`;
}

export function dayTotalsText(day: Day): string {
  const t = dayTotals(day);
  if (t.visits === 0 && t.meals === 0) return "Nothing planned";
  const meals = t.meals > 0 ? ` · ${pluralise(t.meals, "place to eat", "places to eat")}` : "";
  return `${pluralise(t.visits, "visit")}${meals} · ${formatMinutes(t.visitMinutes)} at the sights · ${formatSeconds(t.travelSeconds)} travelling`;
}

export const UNKNOWN_LEG_TEXT = "time not calculated: add how you travel as transport";

/** The drive from the previous base city that starts the day, as one line. */
export function arrivalText(day: Day): string | null {
  const a = day.arrival;
  if (!a) return null;
  const from = a.from_base_city_name ? ` from ${a.from_base_city_name}` : "";
  // A leg into or out of a country travelled by rail has no time (ADR 024): never a made-up one.
  if (a.mode === "unknown" || a.seconds === null || a.meters === null) {
    return `Travel${from} · ${UNKNOWN_LEG_TEXT}`;
  }
  return `${a.mode === "walk" ? "Walk" : "Drive"}${from} · ${formatSeconds(a.seconds)} · ${formatMeters(a.meters)}`;
}

/** "Restaurant · 1 h 15 min" or "Attraction · 2 h": what a stop is, in words, and how long. */
export function stopSummary(item: Item): string {
  const kind = stopKind(item);
  const parts: string[] = [];
  if (item.type === "free_time") parts.push("Free time");
  else parts.push(STOP_KIND_LABEL[kind]);
  parts.push(
    item.duration_minutes === null ? "time not entered" : formatMinutes(item.duration_minutes),
  );
  return parts.join(" · ");
}

/** The sentence a screen reader hears for a stop. */
export function stopSentence(item: Item, ordinal: number | null): string {
  const start = formatClock(item.start_time);
  const end = formatClock(item.end_time);
  const meal = item.type === "meal";
  const source =
    item.duration_source === "user"
      ? "set by you"
      : meal
        ? "typical length"
        : "typical visit length";
  const kind = item.type === "free_time" ? "Free time" : null;
  const when = start ? (end ? `${start} to ${end}` : start) : "Time not set";
  const reasons = item.reason_texts.join(" ");
  const tags = [item.locked ? "Locked" : null, item.origin === "user" ? "Added by you" : null]
    .filter(Boolean)
    .join(" · ");
  return (
    `${ordinal ? `Stop ${ordinal}. ` : ""}${item.type === "free_time" ? "" : `${STOP_KIND_LABEL[stopKind(item)]}. `}${kind ? `${kind}. ` : ""}${item.display_name}. ` +
    `${tags ? `${tags}. ` : ""}${when}. ` +
    `${item.duration_minutes === null ? "Length not entered" : formatMinutes(item.duration_minutes)}, ${source}.${reasons ? ` Why: ${reasons}` : ""}`
  );
}

// ---- day selector ----------------------------------------------------------------------------

function DayPill({
  day,
  active,
  onPress,
}: {
  day: Day;
  active: boolean;
  onPress: (dayIndex: number) => void;
}) {
  const date = day.date ? formatDate(day.date, false) : null;
  return (
    <FocusPressable
      accessibilityRole="tab"
      accessibilityLabel={`Day ${day.day_index}${date ? `, ${date}` : ""}`}
      accessibilityState={{ selected: active }}
      onPress={() => onPress(day.day_index)}
      hitSlop={touchSlop(sizes.control)}
      style={[styles.dayPill, active && styles.dayPillActive]}
      testID={`day-tab-${day.day_index}`}
    >
      <Text style={[styles.dayPillTitle, active && styles.dayPillTextActive]}>
        Day {day.day_index}
      </Text>
      {date ? (
        <Text style={[styles.dayPillDate, active && styles.dayPillTextActive]}>{date}</Text>
      ) : null}
    </FocusPressable>
  );
}

export function DayStrip({
  days,
  value,
  onChange,
}: {
  days: Day[];
  value: number;
  onChange: (dayIndex: number) => void;
}) {
  // Pills share the width when there are few days and scroll sideways when there are many. The
  // text is centred in each pill, with or without a date.
  return (
    <ScrollView
      horizontal
      style={styles.strip}
      contentContainerStyle={styles.stripContent}
      showsHorizontalScrollIndicator={false}
      accessibilityRole="tablist"
    >
      {days.map((d) => (
        <DayPill key={d.id} day={d} active={d.day_index === value} onPress={onChange} />
      ))}
    </ScrollView>
  );
}

// ---- rows ------------------------------------------------------------------------------------

function ArrivalRow({
  day,
  selectable,
  selected,
  onSelect,
}: {
  day: Day;
  selectable: boolean;
  selected: boolean;
  onSelect: () => void;
}) {
  const text = arrivalText(day) as string;
  const routed = day.arrival?.confidence === "routed";
  const label =
    `Transport. ${text}, ${routed ? "routed." : "estimated, a straight-line estimate and not a measured route."}` +
    (day.base_city_name ? ` Arrives in ${day.base_city_name}.` : "");
  return (
    <View style={[styles.row, selected && styles.rowSelected]}>
      <View style={styles.timeCol}>
        <Text style={styles.time}>Start</Text>
      </View>
      <FocusPressable
        accessibilityRole={selectable ? "button" : undefined}
        accessibilityLabel={label}
        accessibilityHint={selectable ? "Highlights it on the map" : undefined}
        accessibilityState={selectable ? { selected } : undefined}
        accessible
        disabled={!selectable}
        onPress={onSelect}
        style={styles.select}
        testID={`arrival-${day.day_index}`}
      >
        <StopMark kind="transport" icon="transport" />
        <View style={styles.cardText}>
          <Text style={styles.title}>
            {day.base_city_name ? `To ${day.base_city_name}` : "Travel"}
          </Text>
          <Text style={styles.meta}>{text}</Text>
        </View>
      </FocusPressable>
    </View>
  );
}

export function StopRow({
  item,
  ordinal,
  selected,
  onSelect,
  onDetails,
}: {
  item: Item;
  ordinal: number | null;
  selected: boolean;
  onSelect: () => void;
  onDetails?: () => void;
}) {
  const start = formatClock(item.start_time);
  const end = formatClock(item.end_time);
  const stop = stopKind(item);
  const eat = isEatKind(stop);
  // A stop the user added is not marked in the list (owner, 2026-11-15); its details still say so.
  // A locked stop wears a small lock beside its name (the spoken label says "Locked").
  return (
    <View style={[styles.row, selected && styles.rowSelected]}>
      <View style={styles.timeCol}>
        <Text style={styles.time}>{start ?? "–"}</Text>
        {end ? <Text style={styles.timeEnd}>{end}</Text> : null}
      </View>
      <View style={styles.body}>
        <View style={styles.cardRow}>
          <FocusPressable
            accessibilityRole="button"
            accessibilityLabel={stopSentence(item, ordinal)}
            accessibilityHint={ordinal ? "Highlights it on the map" : undefined}
            accessibilityState={{ selected }}
            onPress={onSelect}
            style={styles.select}
            testID={`stop-${item.id}`}
          >
            {ordinal ? (
              // Sights are round and green, places to eat rounded-square and orange, and the words
              // below say it too: never colour alone.
              <StopMark kind={eat ? "eat" : "sight"} label={ordinal} />
            ) : (
              <StopMark kind="quiet" icon="clock" />
            )}
            <View style={styles.cardText}>
              <View style={styles.titleLine}>
                <Text style={[styles.title, styles.titleText]}>{item.display_name}</Text>
                {item.locked ? (
                  <View style={styles.lockBadge} testID={`locked-${item.id}`}>
                    <Icon name="lock" size="xs" color={colors.primary} />
                  </View>
                ) : null}
              </View>
              <View style={styles.kindLine}>
                <KindIcon kind={stop} size="xs" />
                <Text
                  testID={`kind-${stop}`}
                  style={[styles.kind, eat ? styles.kindEat : styles.kindSight]}
                >
                  {stopSummary(item)}
                </Text>
              </View>
            </View>
          </FocusPressable>
          {onDetails ? (
            <FocusPressable
              accessibilityRole="button"
              accessibilityLabel={`Details of ${item.display_name}`}
              onPress={onDetails}
              style={styles.chevron}
              testID={`details-${item.id}`}
            >
              <Icon name="chevronRight" size="sm" color={colors.muted} />
            </FocusPressable>
          ) : null}
        </View>
      </View>
    </View>
  );
}

/** Travel between two stops, written into a hairline: ———— Walk · 3 min · 170 m ————. The words
 * for a screen reader still say when a time is only an estimate. */
/** An idle stretch between two stops, in a hairline like a transfer, with no place or icon. */
export function FreeTimeRow({ row }: { row: Extract<DayRow, { kind: "free" }> }) {
  const text = `Free time · ${formatMinutes(row.minutes)} · ${row.start} to ${row.end}`;
  return (
    <View
      style={styles.transfer}
      accessible
      accessibilityLabel={`Free time, ${formatMinutes(row.minutes)}, from ${row.start} to ${row.end}`}
      testID="free-time"
    >
      <View style={styles.transferLine} />
      <Text style={styles.transferText}>{text}</Text>
      <View style={styles.transferLine} />
    </View>
  );
}

export function TransferRow({ row }: { row: Extract<DayRow, { kind: "transfer" }> }) {
  const { transfer, to } = row;
  const routed = transfer.confidence === "routed";
  const text = `${modeLabel(transfer.mode)} · ${formatSeconds(transfer.seconds)} · ${formatMeters(transfer.meters)}`;
  const label =
    `${modeLabel(transfer.mode)} ${to ? `to ${to.display_name}` : "to the next stop"}, ` +
    `${formatSeconds(transfer.seconds)}, ${formatMeters(transfer.meters)}, ${confidenceLabel(transfer.confidence)}` +
    (routed ? "." : ", a straight-line estimate and not a measured route.");
  return (
    <View style={styles.transfer} accessible accessibilityLabel={label}>
      <View style={styles.transferLine} />
      <Text style={styles.transferText}>{text}</Text>
      <View style={styles.transferLine} />
    </View>
  );
}

/** A transport leg the user entered (ADR 032), written into a hairline like computed travel but
 * with its mode: ———— 🚆 Train · 1 h 30 min · 10:12 to 11:42 ————. It opens to be edited. */
export function LegRow({ item, onOpen }: { item: Item; onOpen?: () => void }) {
  if (!isLeg(item)) return null;
  const body = (
    <>
      <View style={styles.transferLine} />
      <View style={styles.startText}>
        <Icon name={MODE_ICON[item.transport.mode]} size="xs" color={colors.text} />
        <Text style={styles.legText} numberOfLines={2}>
          {legLine(item)}
        </Text>
      </View>
      <View style={styles.transferLine} />
    </>
  );
  if (!onOpen) {
    return (
      <View style={styles.transfer} accessible accessibilityLabel={legSentence(item)}>
        {body}
      </View>
    );
  }
  return (
    <FocusPressable
      accessibilityRole="button"
      accessibilityLabel={legSentence(item)}
      accessibilityHint="Opens it to change or remove"
      onPress={onOpen}
      style={styles.legRow}
      testID={`leg-${item.id}`}
    >
      {body}
    </FocusPressable>
  );
}

/** The journey to a new city as the user entered it (ADR 032): it takes the place of the computed
 * arrival row, and of "time not calculated" for a journey into or out of Japan. */
function JourneyRow({ day, item, onOpen }: { day: Day; item: Item; onOpen?: () => void }) {
  if (!isLeg(item)) return null;
  const t = item.transport;
  const to = day.base_city_name ?? t.to_name;
  const words = `${MODE_LABEL[t.mode]} from ${t.from_name} · ${legLine(item).split(" · ").slice(1).join(" · ")}`;
  return (
    <View style={styles.row}>
      <View style={styles.timeCol}>
        <Text style={styles.time}>{formatClock(item.start_time) ?? "Start"}</Text>
      </View>
      <FocusPressable
        accessibilityRole={onOpen ? "button" : undefined}
        accessibilityLabel={`Journey to ${to}. ${legSentence(item)}`}
        accessibilityHint={onOpen ? "Opens it to change or remove" : undefined}
        accessible
        disabled={!onOpen}
        onPress={onOpen}
        style={styles.select}
        testID={`journey-${day.day_index}`}
      >
        <StopMark kind="transport" icon={MODE_ICON[t.mode]} />
        <View style={styles.cardText}>
          <Text style={styles.title}>{`To ${to}`}</Text>
          <Text style={styles.meta}>{words}</Text>
        </View>
      </FocusPressable>
    </View>
  );
}

/** The morning at the stay (ADR 030), written into a hairline like the travel between stops:
 * ———— ⌂ Walk from Hotel Alpen · 10 min · 800 m ————, centred. */
export function StartRow({ day }: { day: Day }) {
  const start = day.start;
  if (!start) return null;
  const to = day.items.find((i) => i.id === start.to_item_id);
  const text = `${modeLabel(start.mode)} from ${start.name} · ${formatSeconds(start.seconds)} · ${formatMeters(start.meters)}`;
  const label =
    `${modeLabel(start.mode)} from your stay, ${start.name}${to ? ` to ${to.display_name}` : ""}, ` +
    `${formatSeconds(start.seconds)}, ${formatMeters(start.meters)}, ${confidenceLabel(start.confidence)}` +
    (start.confidence === "routed" ? "." : ", a straight-line estimate and not a measured route.");
  return (
    <View style={styles.transfer} accessible accessibilityLabel={label} testID="stay-start">
      <View style={styles.transferLine} />
      <View style={styles.startText}>
        <Icon name="home" size="xs" color={colors.muted} />
        <Text style={styles.transferText} numberOfLines={2}>
          {text}
        </Text>
      </View>
      <View style={styles.transferLine} />
    </View>
  );
}

/** A day's stops in time order. Plain views: a day has at most 40 stops. */
export function DayPlanList({
  day,
  previousDay,
  selectedId,
  onSelect,
  onDetails,
  onRowLayout,
  tripId,
}: {
  day: Day;
  previousDay?: Day;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDetails?: (item: Item) => void;
  /** Where each row sits, so a screen can scroll to the stop chosen on the map. */
  onRowLayout?: (id: string, y: number) => void;
  /** The trip these days belong to. Given, a flight shows its status under its row (ADR 036). */
  tripId?: string;
}) {
  const journey = journeyLeg(day);
  const rows = useMemo(
    () => buildDayRows(day).filter((r) => !(r.kind === "leg" && r.item.id === journey?.id)),
    [day, journey],
  );
  const transport = transportPoint(day, previousDay);
  return (
    <View style={styles.list}>
      {journey ? (
        <>
          <JourneyRow
            day={day}
            item={journey}
            onOpen={onDetails ? () => onDetails(journey) : undefined}
          />
          {tripId && hasStatus(journey, day) ? (
            <FlightStatusBlock tripId={tripId} item={journey} />
          ) : null}
        </>
      ) : day.arrival ? (
        <View onLayout={(e) => onRowLayout?.(`arrival-${day.id}`, e.nativeEvent.layout.y)}>
          <ArrivalRow
            day={day}
            selectable={transport !== null}
            selected={transport !== null && selectedId === transport.id}
            onSelect={() => transport && onSelect(transport.id)}
          />
        </View>
      ) : null}
      <StartRow day={day} />
      {rows.length === 0 ? <Text style={styles.empty}>Nothing is planned on this day.</Text> : null}
      {rows.map((row) =>
        row.kind === "item" ? (
          <View key={row.key} onLayout={(e) => onRowLayout?.(row.key, e.nativeEvent.layout.y)}>
            <StopRow
              item={row.item}
              ordinal={row.ordinal}
              selected={selectedId === row.item.id}
              onSelect={() => onSelect(row.item.id)}
              onDetails={onDetails ? () => onDetails(row.item) : undefined}
            />
          </View>
        ) : row.kind === "free" ? (
          <FreeTimeRow key={row.key} row={row} />
        ) : row.kind === "leg" ? (
          <View key={row.key}>
            <LegRow item={row.item} onOpen={onDetails ? () => onDetails(row.item) : undefined} />
            {tripId && hasStatus(row.item, day) ? (
              <FlightStatusBlock tripId={tripId} item={row.item} />
            ) : null}
          </View>
        ) : (
          <TransferRow key={row.key} row={row} />
        ),
      )}
    </View>
  );
}

// ---- the whole view ----------------------------------------------------------------------------

export type PlanMode = "list" | "map";

/**
 * A plan, one day at a time. In list mode the stops fill the space (or flow inside a parent's
 * scroll view with `embedded`); in map mode the map sits above the list and both share the
 * selection: a marker scrolls the list to its stop, a stop moves the map to its marker.
 */
export function PlanDayView({
  days,
  dayIndex,
  onDayChange,
  mode,
  map,
  initialSelectedId = null,
  onSelectionChange,
  onDetails,
  onShowList,
  header,
  embedded = false,
  stays,
  tripId,
}: {
  days: Day[];
  dayIndex: number;
  onDayChange: (dayIndex: number) => void;
  mode: PlanMode;
  /** The map style from the server; null without a connection. */
  map: ClientConfig["map"] | null;
  initialSelectedId?: string | null;
  /** Told when the user selects a stop, so a screen can keep it for when the user comes back. */
  onSelectionChange?: (id: string) => void;
  onDetails?: (item: Item) => void;
  onShowList: () => void;
  /** Shown above the list in list mode (notices, plan notes). */
  header?: ReactNode;
  embedded?: boolean;
  /** The trip's stays, for the map mark of a day whose plan has no morning leg yet. */
  stays?: Stay[];
  /** Given, a flight shows its status under its row (ADR 036). Left out for a preview. */
  tripId?: string;
}) {
  const sorted = useMemo(() => [...days].sort((a, b) => a.day_index - b.day_index), [days]);
  const position = Math.max(
    0,
    sorted.findIndex((d) => d.day_index === dayIndex),
  );
  const day = sorted[position];
  const previousDay = position > 0 ? sorted[position - 1] : undefined;
  // The selection belongs to one day; another day starts with nothing selected.
  const [selection, setSelection] = useState<{ dayId: string; id: string } | null>(() => {
    if (!initialSelectedId || !day) return null;
    return { dayId: day.id, id: initialSelectedId };
  });
  const selectedId = selection && day && selection.dayId === day.id ? selection.id : null;

  const scroller = useRef<ComponentRef<typeof ScrollView>>(null);
  const rowY = useRef(new Map<string, number>());
  const fromMap = useRef(false);
  useEffect(() => {
    if (!selectedId || !fromMap.current) return;
    fromMap.current = false;
    const y = rowY.current.get(selectedId);
    if (y !== undefined) scroller.current?.scrollTo({ y: Math.max(0, y - spacing.sm) });
  }, [selectedId]);

  if (!day) {
    return <EmptyState title="No days" text="This plan has no days." />;
  }

  const select = (id: string) => {
    setSelection({ dayId: day.id, id });
    onSelectionChange?.(id);
  };
  const list = (
    <DayPlanList
      day={day}
      previousDay={previousDay}
      selectedId={selectedId}
      onSelect={select}
      onDetails={onDetails}
      onRowLayout={(id, y) => rowY.current.set(id, y)}
      tripId={tripId}
    />
  );
  const strip = <DayStrip days={sorted} value={day.day_index} onChange={onDayChange} />;

  if (mode === "list") {
    if (embedded) {
      return (
        <View style={styles.embedded}>
          {strip}
          {list}
        </View>
      );
    }
    return (
      <ScrollView ref={scroller} contentContainerStyle={styles.scrollContent}>
        {header}
        {strip}
        {list}
      </ScrollView>
    );
  }

  return (
    <View style={styles.fill}>
      <View style={styles.mapArea}>
        {map ? (
          <ItineraryMap
            day={day}
            previousDay={previousDay}
            map={map}
            onShowList={onShowList}
            stays={stays}
            selectedId={selectedId}
            onSelect={(id) => {
              fromMap.current = true;
              select(id);
            }}
          />
        ) : (
          <OfflineMap />
        )}
      </View>
      <View style={styles.sheet}>
        {/* Clips the day pills and the stops to the sheet's curved top corners. */}
        <View style={styles.sheetClip}>
          {strip}
          <ScrollView ref={scroller} contentContainerStyle={styles.sheetContent}>
            {list}
          </ScrollView>
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  embedded: { gap: spacing.sm, marginHorizontal: -layout.gutter },
  scrollContent: { paddingBottom: spacing.xxl },
  // The map is the smaller part: the stops beneath it are what is read and tapped.
  // Clipped, so a marker dragged past the map's edge never draws over the tabs or the stops.
  mapArea: { flex: 0.8, minHeight: 150, overflow: "hidden", zIndex: 0 },
  // The stops sit on a sheet whose top corners curve over the map's lower edge.
  sheet: {
    flex: 1.5,
    zIndex: 1,
    marginTop: -radius.xl,
    backgroundColor: colors.background,
    borderTopLeftRadius: radius.xl,
    borderTopRightRadius: radius.xl,
    ...shadow.raised,
  },
  // The shadow stays on the sheet; what is drawn inside is cut at the curve, so a day pill that
  // scrolls into a corner follows it instead of poking out over the map.
  sheetClip: {
    flex: 1,
    overflow: "hidden",
    paddingTop: spacing.xs,
    borderTopLeftRadius: radius.xl,
    borderTopRightRadius: radius.xl,
  },
  sheetContent: { paddingBottom: spacing.xl },
  // Never shrinks or clips: its height is its pills' height plus the padding.
  strip: { flexGrow: 0, flexShrink: 0 },
  stripContent: {
    flexGrow: 1,
    alignItems: "center",
    paddingHorizontal: layout.gutter,
    paddingVertical: spacing.sm,
    gap: spacing.sm,
  },
  // Day pills: the day in 14 pt semibold, the date in 13; the chosen one filled green.
  dayPill: {
    flex: 1,
    minWidth: 84,
    minHeight: sizes.control,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xxs,
    alignItems: "center",
    justifyContent: "center",
    borderRadius: radius.md,
    backgroundColor: colors.surfaceMuted,
  },
  dayPillActive: { backgroundColor: colors.selected },
  dayPillTitle: {
    ...type.label,
    fontWeight: weight.semibold,
    color: colors.text,
    textAlign: "center",
  },
  dayPillDate: { ...type.micro, color: colors.muted, textAlign: "center" },
  dayPillTextActive: { color: colors.onPrimary },
  // The list sits 8 dp from the screen edge and every row pads its content by 8 dp, so text is on
  // the 16 dp gutter and a selected row's soft rounded tint has room around it.
  list: { paddingHorizontal: spacing.sm },
  empty: {
    ...type.label,
    color: colors.muted,
    paddingVertical: spacing.md,
    paddingHorizontal: spacing.sm,
  },
  // A stop is a flat row. Selected: a soft tint, announced as selected.
  // No hairline of its own: the travel line between two stops is the divider.
  row: {
    flexDirection: "row",
    gap: spacing.md,
    paddingLeft: spacing.sm,
    borderRadius: radius.md,
  },
  rowSelected: { backgroundColor: colors.selectedSoft },
  timeCol: { width: 40, paddingTop: spacing.md },
  time: { ...type.caption, fontWeight: weight.bold, color: colors.text },
  timeEnd: { ...type.caption, color: colors.muted },
  body: { flex: 1 },
  cardRow: { flexDirection: "row", alignItems: "center" },
  select: {
    flex: 1,
    minHeight: sizes.row,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.md,
    paddingVertical: spacing.sm,
  },
  chevron: {
    width: sizes.control,
    minHeight: sizes.rowCompact,
    alignItems: "center",
    justifyContent: "center",
  },
  cardText: { flex: 1, gap: spacing.xxs },
  title: { ...type.label, fontWeight: weight.semibold, color: colors.text },
  kindLine: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  kind: { ...type.caption, fontWeight: weight.medium },
  kindSight: { color: colors.primary },
  kindEat: { color: colors.accentText },
  meta: { ...type.caption, color: colors.muted },
  titleLine: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  titleText: { flexShrink: 1 },
  // The lock: a small soft-green disc, the same quiet tone as a selected state.
  lockBadge: {
    width: 22,
    height: 22,
    borderRadius: radius.pill,
    alignItems: "center",
    justifyContent: "center",
    backgroundColor: colors.selectedSoft,
  },
  transfer: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: 28,
    paddingHorizontal: spacing.sm,
  },
  transferLine: { flex: 1, height: border.hairline, backgroundColor: colors.border },
  transferText: { ...type.caption, color: colors.muted },
  // A leg the user entered reads a step stronger than computed travel, and is a touch target.
  legText: { ...type.caption, fontWeight: weight.medium, color: colors.text },
  legRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: sizes.rowCompact,
    paddingHorizontal: spacing.sm,
    borderRadius: radius.md,
  },
  // The stay's line: the house and the words together in the middle, a hairline either side.
  startText: { flexShrink: 1, flexDirection: "row", alignItems: "center", gap: spacing.xs },
});
