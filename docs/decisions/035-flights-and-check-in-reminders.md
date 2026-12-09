# ADR 035 — Flights in the plan and check-in reminders

- **Status:** **Proposed** on 2026-12-09 (owner request: "the basic flight features other trip apps
  have"; plan in [`../briefs/plan-flight-status-aviationstack.md`](../briefs/plan-flight-status-aviationstack.md),
  step 0). Nothing is built.
- **Date:** 2026-12-09
- **Amends:** [`032-manual-transport-legs.md`](032-manual-transport-legs.md) (a seventh mode,
  `flight`, and time zones on a leg), [`028-trip-export-and-import.md`](028-trip-export-and-import.md)
  (trip file version 3), and the Phase 9 permission list in [`../security.md`](../security.md)
  section 2.3 and [`../privacy.md`](../privacy.md) (the app asks for one permission: notifications).
- **Related:** [`036-aviationstack-flight-status.md`](036-aviationstack-flight-status.md) (status
  from a provider), [`037-flight-alerts.md`](037-flight-alerts.md) (push alerts),
  [`034-people-devices-and-shared-trips.md`](034-people-devices-and-shared-trips.md),
  [`017-no-budgets-currencies-or-prices.md`](017-no-budgets-currencies-or-prices.md)

## Questions for the owner (recommendations first)

| # | Question | Recommendation |
|---|---|---|
| 1 | **The default check-in reminder:** 24 h before departure, or none until the user sets one? | **None until the user sets one.** Turning it on offers **24 h** as the first value, and the user can change it. Airlines open check-in at different times, and Detour must not guess an airline's rule (hard constraint 5). With no reminder on by default, the app never asks for the notification permission unless the user asked for a reminder. |
| 2 | **Airports:** typed IATA codes only in the first version, or a table of airports (names, codes, positions) loaded from an open data set? | **Typed codes only.** An airport table is a new data source: it needs its own ADR, with its licence and terms read. That can come later without changing what is stored here. |
| 3 | **Where a flight's time zones come from** when the user does not pick one (decision 4)? | **From the leg's From and To points** (the nearest GeoNames city, already imported), then **from the trip's city on that day, shown for the user to confirm**, then **the user picks it**. A time zone is never filled in silently from a guess. |

Smaller choices made here without a question (the owner may change any): flight fields in one
`flight` object inside the leg's `transport` value (decision 2), the flight's end on the plan in
the arrival city's clock (decision 5), and the reminder kept per phone (decision 8).

## Context

ADR 032 added transport legs the user types: train, bus, metro or tram, ferry, taxi, walk, other.
A flight can only be entered today as "other", with no flight number, no airports and no time
zones. Every time in a plan is a local clock time with no zone: that is enough for a train inside
one country and wrong for a flight from Lisbon to Rome. Without a zone, Detour cannot know when
"10:05" actually is, so it can neither remind the user nor ask a provider about the flight.

The owner asked for the flight features other trip apps have: flight status, gate changes, delays,
cancellations and a check-in reminder. This ADR covers the parts that need **no provider and no
server push**: a flight in the plan, its time zones, and a check-in reminder scheduled on the phone.
Flight status is ADR 036; alerts sent by the server are ADR 037. If the owner stops after this ADR,
Detour still has flights in the plan and a working check-in reminder.

The app has no notifications today and asks for no permission at all (Phase 9: location and
"draw over other apps" are removed with `android.blockedPermissions`; `docs/security.md` 2.3,
`docs/privacy.md`).

### What the Expo documentation says (read 2026-12-09)

Read on <https://docs.expo.dev/versions/latest/sdk/notifications/> (no date shown on the page) and
<https://docs.expo.dev/push-notifications/push-notifications-setup/> ("Last updated: November 02,
2026"). Only the first part of the SDK page was read word for word; the rest of that page was read
through a summary and is marked as such below.

- Android 13 and later: the permission prompt "will not appear until at least one notification
  channel is created", so a channel must be created before the permission is requested.
- "If you do not specify a notification channel, `expo-notifications` will create a fallback
  channel for you, named **Miscellaneous**." Detour always names its channel.
- Exact timing: "to schedule a notification that triggers at an exact time, you need to add"
  `SCHEDULE_EXACT_ALARM`. The page says Android 14 and later deny it by default for new installs.
- From the summary of the rest of the page, not read word for word: a date trigger delivers once at
  the given time; a scheduled notification may not be presented when it triggers; once a channel
  exists, only its name and description can be changed.
- **Not stated:** a maximum number of scheduled notifications, or how far ahead one can be
  scheduled.

## Decision

### 1. A flight is a transport leg

1. **Mode `flight`** joins ADR 032's list (`TransportMode` in `models/trips.py`). A flight is a
   transport leg in every other respect. It is an item of the plan: locked, never moved by Optimize
   or recalculation, never crossed. It can sit between two stops of a day or be a journey between
   cities (`is_journey`). It is kept in versions, undo, change sets and shared trips (ADR 034), and
   documents link to it as to any leg (ADR 023). The display name is "Flight to Rome", built from
   the mode and To, as for other legs. Its icon is a plane drawn in the `components/ds` style
   (`Icon` name `flight`).
2. **Flight fields.** `TransportInfo` gains an optional `flight` object, allowed only when
   `mode = flight` (`422 not_flight` otherwise). Unknown fields are refused, as today. Each field is
   checked for format only:
   - `carrier`: the airline's IATA code, 2 characters, letters or digits (for example `TP`, `U2`).
   - `number`: 1 to 4 digits, optionally followed by one letter (for example `1234`, `86A`).
   - `from_airport` and `to_airport`: 3 letters, upper case (for example `LIS`, `FCO`).
   - `departure_tz` and `arrival_tz`: IANA zone names checked against `zoneinfo`.

   **Every field is optional.** A flight without a carrier and number is still a leg. It simply
   gets no status (ADR 036). A flight without `departure_tz` gets no reminder until the user picks
   one. No airline names, seats, booking references, fares or ticket numbers are stored (ADR 017,
   hard constraint 2). A boarding pass belongs in a document.
3. **Read-only values.** The API adds `departure_at` and `arrival_at` to the flight object as UTC
   instants. Each is worked out with `zoneinfo` from the trip's dates, the item's day and times,
   and the two zones, and is null when a needed value is missing. The phone never does time-zone
   arithmetic of its own.

### 2. Time zones

4. **Where the zones come from** (question 3). When the user saves a flight, the app proposes zones
   in this order, and the user confirms or changes them in the form:
   1. **From the leg's From or To point**, when it was picked from the trip (a city, stop or stay
      has a point): the time zone of the nearest `geo.city` with a time zone (GeoNames, already
      imported under its recorded licence). This uses no new data.
   2. **Otherwise the trip's city on that day** (its base city or ADR 024 stop), **shown for the
      user to confirm**: "Time zone: Europe/Lisbon (from Lisbon, your city that day)".
   3. **Otherwise the user picks a zone** from a searchable list of IANA names.

   A zone is stored only after the user has seen it. A typed airport code (question 2) does not
   give a zone, because no airport table exists. If a provider later reports a different zone for
   the airport (ADR 036), the app shows both and never changes the stored one by itself.
5. **Times on the plan.** As for every leg, the start is the departure clock time in the departure
   zone. The user enters a length, or an arrival time in the arrival zone, which the app turns into
   the elapsed length using both zones. The stored `duration_minutes` is always the real elapsed
   time. **The leg's end on the plan is the arrival clock time in the arrival zone**, because the
   stops after a flight happen in the new city's time. Example: Lisbon 10:05 to Rome, 2 h 50,
   arrives 13:55 Rome time, so a 13:30 stop in Rome overlaps the flight. When the arrival is on a
   later local date, or not later than the departure clock on the same date (crossing the date
   line westward), `end_time` is null, as for ADR 032's night train. It is shown as "arrives 07:10
   on 12 March, local time" and must be the last timed item of its day. Without both zones, the end
   is start + length (ADR 032 as built) and the row says "time zones not set".
6. **Days stay zone-free.** A trip's days and the other items keep plain local clock times, as
   today. Only flights carry zones. No other screen changes.

### 3. Check-in reminder (local notification)

7. **What it is.** On a flight leg: "Remind me to check in", off or a number of hours before
   departure (whole hours, 1 to 72). Following question 1, it is off by default and offers 24 h when
   turned on. The notification is scheduled on the phone for `departure_at` minus the offset, with
   the text "Check in for TP 1234 to Rome: departs 10:05 Lisbon time, <date>" (a fixed template;
   without a flight number it reads "Check in for your flight to Rome"). Tapping it opens the trip on
   that day. **No check-in link, no airline rule and no deadline** are shown, because Detour does not
   know them. No provider and no server are involved. The reminder works offline and without ADR
   036 or 037.
8. **Per phone, not per trip.** The setting is kept in the phone's SQLite database, keyed by the
   leg's item id. It is not uploaded, not shared with trip members and not exported, so on a shared
   trip each person sets their own. Detour's own server learns nothing about it.
9. **Kept in step with the plan.** When the app starts, after a sync (including the 60 s refresh of
   shared trips, ADR 034), and after any change or deletion of a leg, its plan or its trip, the app
   cancels the reminders that no longer match and schedules the missing ones. The time, offset and
   text are recomputed each time. A reminder whose time has passed is not scheduled, and a past
   trip (ADR 006) has no reminders.
10. **Delivery is approximate.** Detour does not ask for `SCHEDULE_EXACT_ALARM`: Android 14 and
    later deny it by default, and a check-in reminder does not need to arrive on the exact minute.
    Android may deliver it some minutes late, and the reminder form says so: "Android may deliver
    this a few minutes late."
11. **Channel and permission.** One channel, "Check-in reminders" (ADR 037 adds "Flight alerts" as
    a second channel, so the user can mute either one in Android settings). The app creates the
    channel, then asks for `POST_NOTIFICATIONS` (Android 13 and later) **only when the user first
    turns a reminder on**, after a sentence saying why: "Detour needs permission to show
    notifications so it can remind you to check in." If the user refuses, the switch goes back to
    off and the form says how to allow notifications in Android settings.

### 4. The permission list (amends `docs/security.md` 2.3 and `docs/privacy.md`)

12. When step 2 of the plan is built, `docs/security.md` gets a section "2.3a Notification
    permission": the APK declares `POST_NOTIFICATIONS` and asks for it only as in decision 11. It
    does not declare `SCHEDULE_EXACT_ALARM` or `USE_EXACT_ALARM` (checked with
    `npx expo config --type introspect`, like the blocked permissions). Location and "draw over
    other apps" stay blocked. `docs/privacy.md` changes from "asks for no permission beyond the
    internet" to "asks for one permission, notifications, and only when you turn on a reminder or
    flight alerts". `expo-notifications` is added at the exact version that matches Expo SDK 58,
    with its config plugin, and the native project is never edited by hand (CLAUDE.md).

### 5. Trip file version 3 (amends ADR 028)

13. Export writes **version 3**: a transport stop of mode `flight` carries its `flight` object
    (carrier, number, airports, zones). Import reads versions 1, 2 and 3. An app that knows only
    version 2 refuses a version 3 file with "update the app" (`format_too_new`, as built). Reminder
    settings, flight status (ADR 036) and alert events (ADR 037) are **not** in the file. A flight
    imports as a leg of the manual plan, unchanged.

### 6. API (summary)

14. `TransportMode` gains `flight`. `TransportInfo.flight` is a `FlightInfo` (`carrier`, `number`,
    `from_airport`, `to_airport`, `departure_tz`, `arrival_tz`, all optional) plus the read-only
    `departure_at` and `arrival_at`. `ItemCreate` and `ItemUpdate` accept it as for other legs.
    `GET /v1/timezones/suggest?lat=&lon=` returns the zone of the nearest `geo.city`, or 404 when
    none is near. The OpenAPI file is exported and the client regenerated. No migration is needed:
    `transport` is jsonb validated in Python, and migration `0021` checks only `type`.

### 7. Build order (steps 1 and 2 of the plan; each ends green)

1. **Flight as a transport mode:** the model and validation, zones, `departure_at` and
   `arrival_at`, the overlap rule of decision 5, trip file version 3, the zone suggestion endpoint,
   and the app's Flight mode in Add transport and its row ("Flight TP 1234 · LIS → FCO · 10:05 to
   13:55 Rome time"). Tests: API, validation, zone edge cases (summer time, date line, a missing
   zone), export round trip, components, accessibility, `styleTokens.test.ts`.
2. **Check-in reminder:** `expo-notifications`, the channel and permission flow, the scheduler that
   keeps reminders in step with the plan (decision 9; tested with a fake clock and a fake
   notifications module), and the documents named in decision 12 plus
   `docs/known-limitations.md` (late delivery, no check-in link, no airline rules).

## Alternatives

| Alternative | Why not |
|---|---|
| A separate `flight` table | A flight is a leg: day, position, start, length, lock, versions and export already work for legs (ADR 032 rejected a separate table for the same reasons). |
| Zones on every item and day | It would touch every screen and the planner. Only a flight crosses zones within one item; other legs between zones are rare and can use the flight's rule later. |
| Guess the zone from the airport code | There is no airport table (question 2), and guessing is not allowed (hard constraint 5). |
| An airport table from an open data set now | A new data source, needing its own ADR with its licence and terms read. Typed codes are enough for status lookups (ADR 036 needs only the codes). |
| Reminder on by default at 24 h | It would ask for the notification permission for every flight added, and the 24 h figure would look like an airline rule. |
| Reminder sent by the server as a push | It would need ADR 037's provider for something the phone can do alone and offline. |
| Exact alarms | Denied by default on Android 14 and later, so it would need another permission screen; a few minutes late is acceptable for check-in. |
| Store the reminder on the server, shared by the trip | Each traveller decides their own reminder, and the server would learn nothing useful from it. |

## Consequences

- Flights are first-class legs with zones, so ADR 036 can ask a provider about them and ADR 037
  can alert about them. A flight with no number still works as a leg.
- The app asks for its first permission, and only when the user turns a reminder on. The privacy
  and security documents change in the same step.
- One new pinned Expo module. Nothing native is edited by hand.
- The trip file moves to version 3. Old files keep importing, and an older app refuses a new file.
- Reminders are per phone: a new phone, or a reinstall, starts with none until the user sets them
  again. The app says so where the switch is.
- Overlap and the day list learn one zone-aware rule, for flights only.
