# Known limitations

What Detour does not do, as of Phase 9 (2026-11-15). Each item says why and where it is decided.
Things that are out of scope for good (booking, payments, hotel availability, flight prices, any
language model) are in the [product brief](product-brief.md), section 8.

## Coverage and data

| Limitation | Why | Where |
|---|---|---|
| **Suggestions only in imported regions: Austria and Italy** (Czechia and Hungary not imported yet) | Sights come from the project's own OpenStreetMap import; other places can be trips, but empty ones | ADR 009, ADR 027 |
| **Japan is not imported**; areas in Japan are planned as single cities | Non-Latin names and rail travel (no public transport) | App plan D2, D4; ADR 016 |
| No opening hours: a place may be closed at the planned time | Out of scope | ADR 003 |
| No prices, budgets or currencies | Owner's decision | ADR 017 |
| No restaurant data in the import; no cuisine or meal type | Restaurants are your own places, through Photon or by hand | ADR 026 |
| Visit lengths are defaults by kind of place | No trustworthy source | Brief, section 7 |
| Computed travel times are walking or driving only; some are straight-line estimates, labelled. A train, bus or ferry is entered by hand as a transport leg, with the length the user knows (or "time not entered") | FOSSGIS server limits; no public-transport routing | ADR 004, ADR 013, ADR 032 |
| Without a car, Optimize walks every computed leg, however long; the preview names the walks over 2 km | Owner decision of 2026-11-16 | ADR 032 |
| Add a place's suggested days (recalculation) cannot plan a day that has a transport leg; it names the day, and the user chooses the day and time | Not built in the first step | ADR 032 |
| Photos only where Wikidata or Wikipedia has a free photo; otherwise an illustration | Licence rules | ADR 022 |
| Names are never translated; a romanized name says so | Honest data | ADR 025 |

## Features not built

| Not built | Status |
|---|---|
| **Automatic flight alerts** (gate changes, delays, cancellations pushed to the phone) | Built, tests only (ADRs 036 and 037, steps 5 and 6): needs the owner's Firebase project, the `DETOUR_GOOGLE_SERVICES_JSON` secret and the FCM key on Render before anything reaches a phone; migration `0032` has not run in production; nothing was checked on a device. See the limits below |
| **Public transport routing** | Not built: legs are entered by hand (ADR 032). Phase 10 (Transitous or nothing) is not started |
| Suggested transit time for a leg | Not built; manual legs only (ADR 032) |
| **Weather** | After the MVP; needs an ADR (D6) |
| **Sync between phones, accounts, sharing** | Parked (D5); a trip moves between phones as a `.detour` file (ADR 028) |
| **Offline maps** | Not in the MVP; the map needs a connection, the day list works from the saved copy |
| **Map** tab | A flat world map of the cities of your trips (been and going); it needs the map host, so it is blank offline |
| Your own photos | A trip links its Google Photos albums, which open in Google Photos; showing them inside Detour is dropped (ADR 021, decision 105; Google no longer lets apps read albums they did not create, ADR 031) |
| A cover chosen from the phone on another phone | Not carried by the trip file; the destination photo comes back (ADR 031) |
| Notes, taking a photo of a document with the camera | Shown as not built where they would go (the Add sheet, a place's details, Add document) |
| Saved places, travel preferences, archive (hide) a trip | Dropped by the owner (ADR 021, decision 104); not planned |
| iPhone | Phase 11, on the owner's Mac ([`ios-readiness.md`](ios-readiness.md)) |
| Editing while offline | The saved copy is read-only; changes need a connection (ADR 015) |

## Your data

| Limitation | What to do |
|---|---|
| **Documents live on the phone only** and are deleted by an uninstall | "Back up all trips" with documents ([`backups.md`](backups.md)) |
| Export files are not encrypted | Keep them private ([`privacy.md`](privacy.md)) |
| A reinstall is a new installation: old trips are not visible | Import the backup file |
| The database has no backups of its own (Supabase Free) | The daily "Back up app data" workflow, when Actions runs |
| Trip files made before 2026-11-16 (version 1) carry no stays, transport legs or Car choice | An import of such a file has a car and no stays; files exported now (version 3) carry all three (ADR 032) |
| A flight is typed by hand: its airline code, number and airports are checked for how they are written, not that they exist; a time zone is proposed from the place picked (within 100 km of a known city) or from the home airport (LIS), and is otherwise picked from a list | No airport table and no flight lookup yet (ADR 035); the home airport cannot be changed on the phone yet, and there is no flight status or alert until the next steps are built |
| **Check-in reminders** (ADR 035, step 2): **Android may deliver one a few minutes late** (no exact alarms), and the reminder says so | The app does not ask for exact alarms, which Android 14 denies by default |
| A check-in reminder has **no check-in link, no airline rule and no deadline**: it is the hours before departure you choose (48 by default) | Detour does not know airlines' rules and does not guess them |
| A reminder is **scheduled by the app, so it follows the plan as of the last time the app read it.** A change made by a partner, or on another phone, reaches this phone when the app is opened or comes back to the front (shared trips are also read every minute while one is open); while the app is closed the reminder stays as it was | No background reading or push for it (the alerts of ADR 037 are not built) |
| A reminder needs a start time, the departure's time zone and a date on the flight; a flight less than the reminder's hours away gets none, and the form says so | The server works out the departure instant; with a value missing there is nothing to remind for |
| **Reminders are per phone**: a new phone, or a reinstall, has none until the flight is opened and its reminder set again; the choice is not shared with the trip's members or put in a trip file | Decision 8 of ADR 035 |
| A flight that arrives from a partner or an import has the default reminder (on, 48 h), but **it is scheduled only once notifications are allowed on this phone**, and the app never asks at start: open the flight and save it to be asked | Decision 11 of ADR 035 |
| If notifications are refused, a flight is saved with its reminder off; Android shows its prompt at most twice, then only the phone's settings can allow them | Android's rule |
| The phone keeps at most the 50 soonest reminders; the rest are scheduled as the app runs again | Headroom for the iPhone build, which holds 64 |
| The notification's small icon is the app's default and has not been checked on a device | Nothing in step 2 was run on a phone |
| **Flight status is checked six times at most** (ADR 037, step 5): 3 h, 90, 40 and 10 min before the departure, 20 min after it and 15 min after the arrival, moved by a known delay. A flight shows "Status not known yet" until 3 hours before it leaves. A flight without a start time or a departure zone is never checked | Refresh, within 6 hours of the departure, asks once in between |
| **The poller runs only while the server is awake** (inside the API, ADR 037): if the UptimeRobot monitor stops or Render restarts the service, checks wait; when it wakes, each flight is caught up with one call, and a change whose moment has passed (a gate after take-off) is recorded without an alert. A flight whose last check is more than 6 hours past is not caught up | `docs/deployment.md`, "Keeping it awake" |
| **Status comes from aviationstack's Free plan: about 15 flights in any 31 days** (95 calls for scheduled checks, 5 more for Refresh, 20 a day). When the budget is spent the flight shows "Flight updates paused until <date>: monthly limit reached", with the last status beneath it | ADR 036 decisions 8 and 19; the Basic plan is the exit |
| **Gate and time coverage depends on the airport and the airline**: aviationstack leaves terminal, gate, estimated times or baggage belt empty for many flights, and often fills them only a few hours before departure. Every empty value reads "not known yet"; the app never fills one in | Nothing to do; a status with only "scheduled" is a normal answer |
| **No lookup ahead of time**: a flight added days before is not looked at until 3 hours before it leaves (the free plan's 100 calls a month cannot cover earlier checks, and the provider may not know the flight yet); until then it shows "Status not known yet". Refresh works only within 6 hours of the departure | The check-in reminder is the early warning; ADR 036 decisions 8 and 19 |
| **Status has never been checked against a real answer**: no call was ever made to aviationstack, the parser and the screens were tested on the documentation's example and variants built from it | The owner's check on a phone is step 8 of the flight plan |
| The provider's clock times (scheduled, estimated, actual) are **not shown**: the documentation does not say which clock they are on, so the app shows the delay in minutes, the terminal and the gate, and when the server last asked (on the phone's own clock) | ADR 036 decision 12; the time basis is recorded in each snapshot and settles with the first real answers |
| "Provider not answering", "paused" and "limit reached" notes come from **what the API process remembers**: a Render restart forgets them, and the next Refresh finds out again at the cost of one counted call | `adapters/aviationstack.py`, `AviationstackClient.problem` |
| Status is not shown for a **past trip**, for a flight without its airline code, number or a dated day, or for a leg inside a change preview | Nothing to ask the provider |

## Hosting

| Limitation | Effect |
|---|---|
| Render free: sleeps after 15 idle minutes | An UptimeRobot monitor pings every 5 minutes; if it is missing or a check fails the first request takes about a minute ("Waking the server"). It uses 744 of the 750 free hours: no second Free web service in the workspace |
| Supabase Free: may pause after low activity over 7 days | "The database is paused…": unpause it in the Supabase dashboard; the UptimeRobot monitor and the daily backup keep it active |
| GitHub Actions: free in the public repository, but a schedule is switched off after 60 days without a commit | Re-enable "Back up app data" on its Actions page after a quiet two months |
| Signed with the public debug key until the owner adds a key | [`android-release.md`](android-release.md), section 5 |

## Flight alerts (ADR 037, step 6)

- **Alerts need Google Play services and the API awake.** The poller runs only while the API is
  awake (UptimeRobot, `deployment.md`); a gate change seen late is sent late, and one seen more than a
  day later is not sent (a cancellation is still sent until 12 hours after the departure).
- **A phone without Google Play services gets none.** The app cannot tell before the user turns the
  switch on (asking registers the phone with Firebase); the first try says so and the row stays off.
  The status still shows in the trip.
- **At most once, not exactly once.** An alert is claimed before it is sent; if the server stops
  between the claim and Google's answer, that one alert is lost rather than sent twice. A temporary
  failure is tried again up to three times.
- **A tap on an alert shown while the app is closed has not been checked on a phone.**
- **Whoever is on the flight is chosen by hand** ("Who's on this flight", shared trips only); an
  unchanged flight is for everyone on the trip. A person who is not on the trip gets nothing.
- **No quiet hours**, as the owner chose: a gate change at 03:00 sounds at 03:00. Android's own
  settings for the "Flight alerts" channel can silence it.
- **Fifteen flights a month is the ceiling** (100 calls, six checks a flight): a month of heavy travel
  pauses updates, with "Flight updates paused until <date>"; Basic ($49.99 a month) is the exit and
  needs the owner's decision and an amendment to ADR 005.
- **Alerts and the status screen were never run against Google or aviationstack.** The owner's check
  is [`test-plan-phase-9.md`](test-plan-phase-9.md), section 3a; this file's "never checked" lines
  stay until the owner records that result there.
- **iPhone** needs its own decision (APNs through FCM, an Apple developer account): not built.
