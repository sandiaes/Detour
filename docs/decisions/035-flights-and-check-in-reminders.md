# ADR 035 — Flights in the plan and check-in reminders

- **Status:** **Accepted** on 2026-12-09: the owner answered the three questions below (see "Owner
  decisions"; questions 1 and 2 differ from the recommendation). Written as **Proposed** the same day
  (owner request: "the basic flight features other trip apps have"; plan in
  [`../briefs/plan-flight-status-aviationstack.md`](../briefs/plan-flight-status-aviationstack.md),
  step 0). **Step 1 of the plan is built** (2026-12-10, tests only, nothing checked on a device; see
  "Step 1 as built" below). **Step 2 of the plan (the reminder) is built** (2026-12-10, tests only, nothing
  checked on a device; see "Step 2 as built" below).
- **Date:** 2026-12-09
- **Amends:** [`032-manual-transport-legs.md`](032-manual-transport-legs.md) (a seventh mode,
  `flight`, and time zones on a leg), [`028-trip-export-and-import.md`](028-trip-export-and-import.md)
  (trip file version 3), and the Phase 9 permission list in [`../security.md`](../security.md)
  section 2.3 and [`../privacy.md`](../privacy.md) (the app asks for one permission: notifications).
- **Related:** [`036-aviationstack-flight-status.md`](036-aviationstack-flight-status.md) (status
  from a provider), [`037-flight-alerts.md`](037-flight-alerts.md) (push alerts),
  [`034-people-devices-and-shared-trips.md`](034-people-devices-and-shared-trips.md),
  [`017-no-budgets-currencies-or-prices.md`](017-no-budgets-currencies-or-prices.md)

## Questions for the owner (recommendations first; answered 2026-12-09, see "Owner decisions")

| # | Question | Recommendation |
|---|---|---|
| 1 | **The default check-in reminder:** 24 h before departure, or none until the user sets one? | **None until the user sets one.** Turning it on offers **24 h** as the first value, and the user can change it. Airlines open check-in at different times, and Detour must not guess an airline's rule (hard constraint 5). With no reminder on by default, the app never asks for the notification permission unless the user asked for a reminder. |
| 2 | **Airports:** typed IATA codes only in the first version, or a table of airports (names, codes, positions) loaded from an open data set? | **Typed codes only.** An airport table is a new data source: it needs its own ADR, with its licence and terms read. That can come later without changing what is stored here. |
| 3 | **Where a flight's time zones come from** when the user does not pick one (decision 4)? | **From the leg's From and To points** (the nearest GeoNames city, already imported), then **from the trip's city on that day, shown for the user to confirm**, then **the user picks it**. A time zone is never filled in silently from a guess. |

## Owner decisions (2026-12-09)

1. **The check-in reminder is on by default, 48 h before departure** (not the recommendation). Decisions
   7 and 11 are written to match: every flight with a departure time and zone gets a reminder unless
   the user turns it off or changes the hours.
2. **Typed airport codes, with Lisbon Humberto Delgado (`LIS`) as the default airport** (decision 4a).
   Other airports are typed codes. No airport table.
3. **Time zones** as recommended (decision 4), with the default airport's zone added first.

Smaller choices made here without a question (the owner may change any): flight fields in one
`flight` object inside the leg's `transport` value (decision 2), the flight's end on the plan in
the arrival city's clock (decision 5), the reminder kept per phone (decision 8), and the home
airport prefilled as From, or as To on the trip's last day (decision 4a).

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

   ADR 037 (owner decision 1 there) adds `travellers`, the person ids of the trip members on this
   flight, all members by default, when alerts are built; until then it does not exist.

   **Every field is optional.** A flight without a carrier and number is still a leg. It simply
   gets no status (ADR 036). A flight without `departure_tz` gets no reminder until the user picks
   one. No airline names, seats, booking references, fares or ticket numbers are stored (ADR 017,
   hard constraint 2). A boarding pass belongs in a document.
3. **Read-only values.** The API adds `departure_at` and `arrival_at` to the flight object as UTC
   instants. Each is worked out with `zoneinfo` from the trip's dates, the item's day and times,
   and the two zones, and is null when a needed value is missing. The phone never does time-zone
   arithmetic of its own.

### 2. Time zones

4a. **The default airport** (owner decision 2). A per-phone setting under More, "Home airport", holds
   an airport code, its name and its zone. It starts as **`LIS`, "Lisbon Humberto Delgado",
   `Europe/Lisbon`**, entered once here by the owner, not looked up. On a new flight, the From airport
   is prefilled with it. On a flight added on the trip's last day, the To airport is prefilled with it
   instead, because that is usually the flight home. The user can type over either. Every other
   airport is a typed code. The setting is not uploaded, shared or exported.
4. **Where the zones come from** (question 3). When the user saves a flight, the app proposes zones
   in this order, and the user confirms or changes them in the form:
   0. **The default airport's zone**, for a From or To code equal to the home airport's code
      ("Europe/Lisbon, your home airport").
   1. **From the leg's From or To point**, when it was picked from the trip (a city, stop or stay
      has a point): the time zone of the nearest `geo.city` with a time zone (GeoNames, already
      imported under its recorded licence). This uses no new data.
   2. **Otherwise the trip's city on that day** (its base city or ADR 024 stop), **shown for the
      user to confirm**: "Time zone: Europe/Lisbon (from Lisbon, your city that day)".
   3. **Otherwise the user picks a zone** from a searchable list of IANA names.

   A zone is stored only after the user has seen it. A typed airport code other than the home
   airport's (decision 4a) does not give a zone, because no airport table exists. If a provider later reports a different zone for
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
   departure (whole hours, 1 to 72). Following owner decision 1, it is **on by default at 48 h** for
   every flight that has a departure time and zone. The user can turn it off or change the hours.
   A reminder whose time has already passed when the flight is saved (a flight less than 48 h away)
   is not scheduled, and the form says so. The notification is scheduled on the phone for `departure_at` minus the offset, with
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
    channel, then asks for `POST_NOTIFICATIONS` (Android 13 and later) **when the user first saves a
    flight with its reminder on** (the default), after a sentence saying why: "Detour needs
    permission to show notifications so it can remind you to check in, 48 h before departure." It
    never asks at app start. If the user refuses, the flight is saved, its reminder switch shows off,
    and the form says how to allow notifications in Android settings; the app does not ask again
    until the user turns a reminder on.

### 4. The permission list (amends `docs/security.md` 2.3 and `docs/privacy.md`)

12. When step 2 of the plan is built, `docs/security.md` gets a section "2.3a Notification
    permission": the APK declares `POST_NOTIFICATIONS` and asks for it only as in decision 11. It
    does not declare `SCHEDULE_EXACT_ALARM` or `USE_EXACT_ALARM` (checked with
    `npx expo config --type introspect`, like the blocked permissions). Location and "draw over
    other apps" stay blocked. `docs/privacy.md` changes from "asks for no permission beyond the
    internet" to "asks for one permission, notifications, when you first save a flight (for its
    check-in reminder) or turn on flight alerts". `expo-notifications` is added at the exact version that matches Expo SDK 58,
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

## Step 1 as built (2026-12-10)

Built: the model and validation, the zones and the read-only instants, the overlap rule of decision
5, trip file version 3, `GET /v1/timezones/suggest`, and the app's Flight mode. Not built (step 2 or
later): the reminder, the notification permission, `expo-notifications`, the Home airport **setting**
under More (decision 4a: the app uses the default airport as a constant, `HOME_AIRPORT` in
`domain/flights.ts`; changing it is not possible yet). Choices the build made where this ADR left a
detail open (the owner may change any):

1. **Names.** The plan's step 1 listed flat fields (`carrier_iata`, `flight_number`, `from_airport_iata`,
   `departure_at_utc`). This ADR's names win, as the plan says: one `flight` object with `carrier`,
   `number`, `from_airport`, `to_airport`, `departure_tz`, `arrival_tz`, and read-only `departure_at`
   and `arrival_at` (UTC instants). `422 not_flight` is a validation error whose message starts
   with `not_flight`.
2. **Case.** Codes are upper-cased and trimmed on write ("tp" is saved as `TP`); an empty string is
   the same as not given. A flight number needs its airline code (`422`).
3. **The arrival time (decision 5).** The phone does no time-zone arithmetic (decision 3), so an
   arrival time is sent to the server, not turned into a length on the phone. `flight.arrival_time`
   (local at the arrival airport) is accepted on write, **never stored**, and used only when
   `duration_minutes` is not sent in the same request: the length is the elapsed time until the next
   moment the arrival airport's clock shows that time (`422 arrival_needs_zones` without both zones,
   the day's date and the start; `422 flight_too_long` over 24 h, enter the length instead). On read
   the same two fields come back worked out: `arrival_time` (the arrival clock in the arrival zone)
   and `arrival_date` (its local date), so the app can write "arrives 03:00 on Sun 2 May, local
   time" without arithmetic. `departure_at`, `arrival_at`, `arrival_time` and `arrival_date` are
   ignored on write and never stored; a trip file that carries them is read without them.
4. **The end on the plan** is stored in `end_time` as decision 5 says: the arrival clock in the
   arrival zone when both zones, the day's date, the start and the length are known and the flight
   lands later the same local date; otherwise (another local date, or an earlier clock time) it is
   null and the flight takes the rest of its day; without both zones it is start + length. A
   departure time inside a clock change is read as the first of the two possible moments.
5. **The zone suggestion** (`GET /v1/timezones/suggest?lat=&lon=`) returns the zone of the nearest
   `geo.city` that has one **within 100 km**, with that city's name and distance, or 404. The app
   proposes it for a place picked as From or To, and for the trip's city that day (departure only:
   where a flight lands is not where the user was, so the arrival end has no "city that day"
   proposal). A proposal is shown with where it came from, is saved with the form, and "Not set" is
   always possible. The list to pick from is the tz database's `zone.tab` names plus `UTC`
   (`domain/timeZones.ts`).
6. **Trip file version 3.** The server writes 3 and reads 1, 2 and 3; it does not check that a
   version 1 or 2 file has no flight. The phone's own wrapper (`exchange/archive.ts`) writes 3 and
   reads 1 to 3.
7. **No new migration, no new dependency, no new provider.** The `tzdata` the server uses is the
   operating system's through `zoneinfo`.

## Step 2 as built (2026-12-10)

Built: the check-in reminder, the notification permission flow, `expo-notifications` with its config
plugin, and the documents of decision 12. **Tests only; nothing was run on a phone** (the tests use a fake
phone with a clock the test moves, `testing/fakeNotifier.ts`, and the native module is mocked). Not built:
the Home airport **setting** under More (decision 4a; `LIS` is still a constant) and everything of ADRs 036 and
037. Choices the build made where this ADR left a detail open (the owner may change any):

1. **Package.** `expo-notifications` **58.1.9**, pinned exactly: the version Expo's own list for SDK 58
   gives (`~58.1.9` in `expo/bundledNativeModules.json`). Added to `app.json` as a plain plugin, no icon or
   colour option. Its Android manifest declares `POST_NOTIFICATIONS` and `RECEIVE_BOOT_COMPLETED` (so
   Android's alarms are set again after a restart). `SCHEDULE_EXACT_ALARM` and `USE_EXACT_ALARM` are
   added to `android.blockedPermissions`, and `plugins/permissions.test.js` fails if the library ever declares a
   permission beyond those two. **A finding to know:** the library depends on `com.google.firebase:firebase-messaging`
   25.0.1, so Firebase Cloud Messaging client code is in the APK although step 2 reads no push token and uses
   local notifications only. It is not set up without the project's `google-services.json` (ADR 037, step 6).
   The merged manifest of a built APK was **not** looked at: check it with `aapt dump permissions`.
2. **Where it lives.** `domain/checkins.ts` (the rules, pure), `notifications/notifier.ts` (the interface),
   `notifications/device.ts` (expo-notifications), `notifications/store.ts` (the per-phone setting, SQLite table
   `flight_reminder`), `notifications/RemindersProvider.tsx` (keeps the phone in step with the plans), and
   `components/ReminderField.tsx` in the flight form (Add transport). `DataProvider` gained `subscribe` so the provider
   hears every read, put, update, forget and invalidate.
3. **The setting (decision 8).** Only a choice that differs from the default (on, 48 h) is stored; "off" is stored as 0
   hours. Settings of trips that are gone from the person's trip list are dropped. Nothing about a reminder is sent to the
   server; the form's request bodies carry no reminder field (tested).
4. **The notification.** Title "Check-in reminder"; body the decision 7 template ("Check in for TP 1234 to Rome: departs
   21:00 Lisbon time, Sat 1 May", or "Check in for your flight to Rome"); a missing clock or date is left out, never invented.
   One notification per flight, identifier `checkin:<item id>`, on the channel `checkin-reminders` ("Check-in reminders"),
   a date trigger with `delivery: "bestEffort"` (never an exact alarm). Its data carries the trip, plan, day and item so a
   tap can open the trip, and so the phone's set can be read back and compared with the plan.
5. **Kept in step (decision 9).** `sync` reads the person's trips and each current trip's active plan (a trip with dates, status
   `active`, whose last day is not more than two days past) through the app's own cache: a read of this session when it is
   under a minute old, else the server, else the copy on the phone, so it works offline. It runs when the app starts and the
   server is reached, after any read, put, update, forget or invalidate of the trips or a plan (so after an edit, a deletion,
   a partner's change read by a shared trip's 60 s refresh), after a setting changes, and when the app comes back to the front
   (at most once a minute, forcing a new read). One run at a time; a change during a run asks for one more.
   It cancels reminders that no longer match (a removed leg, a moved time or text, a deleted or past trip) and schedules the
   missing ones. **A trip whose plan could not be read keeps its reminders** (a bad connection never wipes them); a trip no
   longer in the list loses them. Only the 50 soonest are held (the iPhone build will hold 64).
   **It does not run while the app is closed**, so a partner's change reaches this phone's reminders the next time the app
   opens (`docs/known-limitations.md`).
6. **The permission flow (decision 11).** Saving a flight whose reminder is on and which has a start time and a departure zone
   shows a sheet first ("Detour needs permission to show notifications so it can remind you to check in, 48 h before
   departure.", with "Allow notifications" and "Save without a reminder") when Android has never been asked; only
   "Allow" shows Android's prompt, after the channel is created. Refused (or "Save without a reminder"): the flight is saved, its
   reminder is stored off, and a sheet says how to allow notifications. The app never asks at start. Turning a reminder on again
   after a refusal asks again while Android still allows it. When the permission is not given, `sync` schedules nothing.
7. **A flight that did not come from this form** (a partner's, an import) has the default reminder in the plan but is scheduled only
   once notifications are allowed on this phone, which happens the first time a flight is saved with its reminder on, because
   the app never asks at start. This is recorded in `known-limitations.md`.
8. **"The reminder time has passed" (decision 7).** The phone does no time-zone arithmetic, so it learns the departure instant from the
   server's answer to the save; if the reminder's time is already behind the phone's clock, a sheet says so after saving.
9. **A tap (decision 7).** Opens the trip's overview on that day with the flight selected, with Trips under it (also when the app
   was started by the tap), once per delivered notification.

## Alternatives

| Alternative | Why not |
|---|---|
| A separate `flight` table | A flight is a leg: day, position, start, length, lock, versions and export already work for legs (ADR 032 rejected a separate table for the same reasons). |
| Zones on every item and day | It would touch every screen and the planner. Only a flight crosses zones within one item; other legs between zones are rare and can use the flight's rule later. |
| Guess the zone from the airport code | There is no airport table (question 2), and guessing is not allowed (hard constraint 5). |
| An airport table from an open data set now | A new data source, needing its own ADR with its licence and terms read. Typed codes are enough for status lookups (ADR 036 needs only the codes). |
| Reminder off until the user sets one (the recommendation) | The owner chose on by default at 48 h: a reminder is the point of entering a flight. The permission prompt moves to the first saved flight. |
| Reminder at 24 h | The owner chose 48 h. Either is the user's value, not an airline rule; the form lets the user change it. |
| A server-side home airport per person | A per-phone setting is enough for a prefill, and needs no migration. |
| Reminder sent by the server as a push | It would need ADR 037's provider for something the phone can do alone and offline. |
| Exact alarms | Denied by default on Android 14 and later, so it would need another permission screen; a few minutes late is acceptable for check-in. |
| Store the reminder on the server, shared by the trip | Each traveller decides their own reminder, and the server would learn nothing useful from it. |

## Consequences

- Flights are first-class legs with zones, so ADR 036 can ask a provider about them and ADR 037
  can alert about them. A flight with no number still works as a leg.
- The app asks for its first permission when the user first saves a flight (its reminder is on by
  default). The privacy
  and security documents change in the same step.
- One new pinned Expo module. Nothing native is edited by hand.
- The trip file moves to version 3. Old files keep importing, and an older app refuses a new file.
- Reminders are per phone: a new phone, or a reinstall, starts with none until the user sets them
  again. The app says so where the switch is.
- Overlap and the day list learn one zone-aware rule, for flights only.
