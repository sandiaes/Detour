# Plan: flights, check-in reminders and flight status through aviationstack

**Status:** plan only, written 2026-12-09 at the owner's request. Nothing is built, nothing is
approved. Detour has no flights, no notifications and no flight-data provider today. Each step below
needs the owner's approval, and steps 1 to 6 need the ADRs of step 0 first (CLAUDE.md rules 3 and 4).

**Step 0 done on 2026-12-09:** ADRs [035](../decisions/035-flights-and-check-in-reminders.md),
[036](../decisions/036-aviationstack-flight-status.md) and [037](../decisions/037-flight-alerts.md)
are written (Proposed), `docs/api-evaluation.md` section 16 holds the verified summary, and
`services/api/tests/fixtures/aviationstack/` holds the documentation's examples. The owner skipped
the hand-made calls, so **no real response was recorded**: what only real responses can settle is
listed in ADR 036. The ADRs supersede section 2 of this plan where they differ (six checks, a rolling
31-day cap).

**Owner's answers, 2026-12-09:** check-in reminder on by default at 48 h; typed airport codes with
Lisbon Humberto Delgado (`LIS`) as the default airport; everything else as recommended. ADR 035 is
accepted. The owner then chose to treat Detour as personal use of the Free plan without writing to
apilayer, so ADRs 036 and 037 are accepted too.
**Step 1 built on 2026-12-10** at the owner's request (tests only; see "Step 1 as built" in ADR 035
for the names and choices that differ from the step's text below, which ADR 035 supersedes).
**Step 2 built on 2026-12-10** (tests only, nothing checked on a device; "Step 2 as built" in ADR 035). **Step 3 built on 2026-12-10** (tests only against
the documentation's examples; no call was ever made to aviationstack; "Step 3 as built" in ADR 036). **Step 4
built on 2026-12-10** (status on read and "Refresh now", tests only, nothing checked on a device; "Step 4 as
built" in ADR 036 names where the build chose a detail). **Step 5 built on 2026-12-10** (the poller
and change detection, tests only, migration `0031` not yet run; "Step 5 as built" in ADR 037). **Step 6
built on 2026-12-10** (push through FCM, tests only with a fake FCM client, no call ever made to
Google, migration `0032` not yet run; "Step 6 as built" in ADR 037, with the owner's part in order).
Step 7 (the review) is done, 2026-12-11 (ADR 037, "Step 7 review"). **Step 8 (documents, tour) is written, 2026-12-11; the owner's check on a phone is not done** (ADR 037, "Step 8 as built"; `docs/test-plan-phase-9.md` section 3a).

**What the owner asked for:** the basic flight features other trip apps have: flight status, gate
changes, delays, cancellations and a check-in reminder. The comparison with TripIt, Lambus and the
others, and the choice of aviationstack over FlightStats (Cirium), AeroDataBox and FlightAware, were
discussed in the session of 2026-12-09. Of the seven apps reviewed, only Lambus names its source in
writing (OAG, in its terms of use, section 3.3 a). Cirium lists TripIt as a customer. Both are
enterprise providers with trials only.

**How to use this file:** give Claude one step at a time, in order, in a new session. Review the
result and commit before the next step. The model and effort lines are suggestions, as in
`docs/build-prompts.md`.

---

## 1. Facts this plan relies on (read 2026-12-09)

Re-check every figure in step 0 before it goes into an ADR. Do not copy numbers from this table.

| Fact | Source | Mark |
|---|---|---|
| aviationstack **Free** plan: $0, **100 requests a month**, no support, **non-commercial use**, full aviation data, **real-time flights**, **HTTPS** | <https://aviationstack.com/product> | Read on the official page |
| **Basic** plan: $49.99 a month ($44.99 billed yearly), 10,000 requests, then $0.019996 a request, commercial use, historical flights, airline routes, autocomplete, **flight schedules, future flights** | <https://aviationstack.com/product> | Read on the official page |
| The FAQ suggests building delay notifications by **polling**: cache the first flight data and check for changes to status or gate | <https://aviationstack.com/faq> | Read on the official page |
| The FAQ: the Free plan is "to implement the API and try it out"; once use "requires a commercial license", a paid plan is needed | <https://aviationstack.com/faq> | Read on the official page |
| The API documentation (`aviationstack.com/documentation`) now redirects to `docs.apilayer.com`, which sends the browser to a SwaggerHub login | redirect seen 2026-12-09 | **Not read**: step 0 |
| `aviationstack.com/terms` redirects to Idera's **website** terms of use (<https://www.ideracorp.com/Legal/Terms-of-Use>), which cover the site, not the API data | read 2026-12-09 | The **API** terms (caching, storage, display, attribution, meaning of "non-commercial") are **not read**: step 0 |
| Endpoint `GET /v1/flights` with `flight_iata`, `flight_status`, `flight_date`. The response has a departure and an arrival block with airport, terminal, gate, scheduled, estimated and actual times, delay and time zone. `flight_date` and `/flightsFuture` appear to be paid features | apilayer blog and third-party reviews found by search | **Unverified**: step 0 |
| Older tutorials say the Free plan is HTTP only; the official pricing page now lists HTTPS on Free | pricing page above | The tutorials are out of date |
| The API is kept awake: an UptimeRobot monitor calls `/v1/health/ready` every 5 minutes, so Render does not spin it down; it uses 744 of the 750 free instance hours, so there is no room for a second Render service | `docs/deployment.md`, `docs/known-limitations.md` | Already in place (owner) |
| Render free services "restart at any time" and have an ephemeral filesystem | `docs/deployment.md` (<https://render.com/docs/free>) | Recorded earlier |
| Expo: Android push needs Firebase Cloud Messaging (FCM) credentials; `expo-notifications` works with any push service, and a server may send to FCM directly | <https://docs.expo.dev/push-notifications/faq/>, <https://docs.expo.dev/push-notifications/sending-notifications-custom/> | From search results; read the pages in step 0 |

### What the facts mean for the design

1. **100 requests a month for the whole server.** The owner, the partner and every shared trip use
   the same key. A flight number on a date is polled once, however many trips hold it. The budget
   is enforced before each call (architecture rule; `adapters/budget.py` counts by day, so a
   monthly cap must be added).
2. **The Free plan has real-time flights only.** "Future flight" and "flight schedules" are on
   Basic. The app therefore **cannot look a flight up when the user adds it weeks ahead**. The user
   types it in, Detour stores it as the user's data, and the first provider call happens close to
   departure. Step 0 measures how far ahead `/v1/flights` returns a flight (same day? the next
   day?).
3. **Non-commercial use.** Detour is the owner's own app: no revenue, not in an app store (ADR 008),
   used by the owner and a partner. That seems to fit, but the API terms decide (step 0). The ADR
   must say that if Detour ever serves other people, it moves to a paid plan or turns the feature off.
4. **The key goes in the query string** (`access_key=`). The repository is public (ADR 007
   addendum), so the key lives only in Render's settings, and the logging redaction
   (`src/detour_api/logging.py`) must scrub `access_key=` from every URL before anything is written.
   No test, CI job or app ever calls aviationstack (architecture rule).
5. **Never invent data** (rule 5). A gate, delay or status the provider does not give is shown as
   unknown. Every value says where it came from and when: "aviationstack · updated 14:32". The
   check-in time is the user's choice, never a guessed airline rule.
6. **No LLM** (rule 1). Notification texts are fixed templates with reason codes. No reading of
   booking emails.
7. **No scheduler outside the API.** The server is always awake (UptimeRobot), so polling runs as a
   background task inside the API process, like the photo resolver (`images/background.py`): no
   Supabase Cron, no `pg_net`, no internal endpoint, no cron secret, no second Render service (the
   free hours are already used). Every due check is stored in the database, so a Render restart only
   delays the next poll.

---

## 2. Polling budget (proposal for ADR 036)

Each poll is one request per flight (a flight number on a date):

| When | Why |
|---|---|
| 26 h before departure (or as soon as the provider returns the flight, per step 0) | First check: the flight exists, terminal, first estimate |
| 3 h before | Delay, cancellation |
| 90 min before | Gate (often assigned around now) |
| 40 min before | Gate change, delay |
| 10 min before | Last gate change, boarding delay |
| 20 min after the estimated departure | Departed or delayed |
| 15 min after the estimated arrival | Landed, arrival gate |

That is **7 requests a flight**, about **13 flights a month** within a 95-request cap. The 5
requests left are kept for "Refresh now" in the app: at most once every 15 minutes per flight,
only within 6 hours of departure.

When the budget is used up, the app says so plainly ("Flight updates paused until 1 January:
monthly limit reached"). The check-in reminder keeps working, because it never uses the provider.
The day boundary is UTC, as in `adapters/budget.py`. The month boundary is aviationstack's billing
month, to be confirmed in step 0.

---

## 3. Steps

Summary:

| Step | What | Model | Effort |
|---|---|---|---|
| 0 | Verify the terms, test the API by hand, write ADRs 035 to 037 | Claude Opus | High |
| 1 | Flight as a transport mode (no provider) | Claude Sonnet | High |
| 2 | Check-in reminder as a local notification (no provider, no push) | Claude Sonnet | High |
| 3 | aviationstack adapter, cache and budget (backend, no endpoint) | Claude Sonnet | High |
| 4 | Flight status shown in the app on read (pull, no push) | Claude Sonnet | High |
| 5 | Background poller inside the API and change detection | Claude Opus | High |
| 6 | Push notifications through FCM | Claude Sonnet | High |
| 7 | Security and privacy review of steps 3 to 6 | Claude Opus | High |
| 8 | Documents, end-to-end flow, owner's check on a phone | Claude Sonnet | Medium |

Steps 1 and 2 are useful on their own and need no provider: if the owner stops there, Detour has
flights in the plan and a check-in reminder. Steps 3 and 4 give status without notifications.
Steps 5 and 6 add the automatic alerts.

---

### Step 0: verify, decide, write the ADRs

**Recommended model:** Claude Opus  
**Effort:** High  
**Owner's part:** create a free aviationstack account; make 3 to 5 calls by hand (a flight later
today, a flight tomorrow, a cancelled or delayed one if possible) and give the JSON to Claude with
the key removed; answer the open questions.

1. Read and quote, with the date read:
   - the aviationstack API terms (apilayer), privacy policy and documentation: endpoints, fields,
     `flight_status` values, rate limit, which parameters the Free plan allows, how far ahead
     real-time flights reach, the billing month, attribution and display rules, caching and
     storage rules, and what "non-commercial" means;
   - Expo push with FCM sent from our own server;
   - FCM's price and limits (Firebase pages).

   A host this environment does not allow is requested from the owner, never worked around.
2. Save the owner's responses as recorded fixtures in `services/api/tests/fixtures/aviationstack/`,
   with the key and any personal data removed.
3. Write the ADRs (status Proposed; context, decision, alternatives, consequences; format of ADR
   032 and 034):
   - **ADR 035, flights in the plan and check-in reminders:** an amendment to ADR 032 (mode
     `flight`), the flight fields, time zones, local notifications, the notification permission
     (an amendment to the Phase 9 permission list in `docs/security.md`), and the trip file
     version 3.
   - **ADR 036, aviationstack as the flight-status provider:** the terms with the date read, the
     Free plan limits, the budget of section 2, the fallback (last known value, labelled, then
     "unknown"), the User-Agent, the timeout, the cache, the key handling, attribution, and the exit
     plan (Basic plan, or switching to AeroDataBox behind the same adapter interface). Update
     `docs/api-evaluation.md` with the verified summary.
   - **ADR 037, alerts:** the background poller inside the API (it relies on the UptimeRobot
     monitor of `docs/deployment.md`; no new hosting), FCM as a new provider, push tokens, who
     receives which alert, quiet hours if any, and the notification templates.
4. Questions for the owner, at the top of the ADRs:
   - Who gets alerts on a shared trip: every member, or only the people marked as on the flight?
   - The default check-in reminder: 24 h before, or none until the user sets one?
   - Which alerts: gate assigned, gate changed, delay of 15 min or more, cancelled, diverted,
     departed, landed?
   - Can the aviationstack key and the FCM service-account key go into Render's settings?
5. Stop. Show the ADRs to the owner. Build nothing.

---

### Step 1: flight as a transport mode

**Recommended model:** Claude Sonnet  
**Effort:** High

- **Model.** `TransportMode` gains `flight` (`models/trips.py`). `TransportInfo` gains optional
  flight fields, validated by format only:
  - `carrier_iata`: 2 characters;
  - `flight_number`: 1 to 4 digits, optionally followed by a letter;
  - `from_airport_iata` and `to_airport_iata`: 3 letters;
  - `departure_tz` and `arrival_tz`: IANA names.

  Times stay local, as today. The API also returns a read-only `departure_at_utc` worked out with
  `zoneinfo`, so the phone never does time-zone arithmetic.
- **Where the time zone comes from** (decided in ADR 035; never guessed silently):
  1. the airport's nearest `geo.city.timezone` when the gazetteer has the country;
  2. otherwise the trip city's time zone, shown to the user to confirm;
  3. otherwise the user picks it.

  Airport names and codes: either a small `geo.airport` table from OurAirports (public domain; the
  source and its licence recorded in ADR 035, loaded by the importer), or typed codes only in the
  first version. ADR 035 chooses.
- **Database.** `transport` is jsonb validated in Python, and migration `0021` checks only `type`.
  A new migration is needed only if `geo.airport` is added.
- **Export and import.** Trip file version 3 (`FORMAT_VERSION`), and version 2 files still import.
- **App.** Add transport: a Flight mode with its icon, fields for airline and number, from and to
  airports, and departure and arrival times. The day list shows "Flight TP 1234 · LIS → FCO ·
  10:05". Follow `docs/design.md` and pass `styleTokens.test.ts`.
- **Tests and checks.** Tests: API, model validation, export round trip, components, accessibility.
  Run `python scripts/export_openapi.py`, then `npm run generate`.

**Done when:** a flight can be added, edited, exported, imported, undone and shown, and every
check passes.

---

### Step 2: check-in reminder (local notification)

**Recommended model:** Claude Sonnet  
**Effort:** High

- Add `expo-notifications` (exact version pinned) with its config plugin; never edit the native
  project. Ask for `POST_NOTIFICATIONS` (Android 13 and later) only when the user first turns a
  reminder on, with a sentence saying why. Exact alarms are not needed: Android may deliver a few
  minutes late, and the reminder says so.
- On a flight leg: "Remind me to check in", off or a number of hours before departure (the user's
  value; the default comes from ADR 035). Scheduled for `departure_at_utc` minus the offset.
- Keep the scheduled set in step with the trips:
  - when the app starts, after a sync, and after any edit or deletion, cancel what is no longer
    true and schedule what is missing;
  - a shared trip changed by the partner is picked up at the next sync (60 s refresh, ADR 034);
  - the per-phone setting lives in SQLite.
- Tapping the notification opens the trip on that day.
- Update `docs/privacy.md` and `docs/security.md` (the new permission), and
  `docs/known-limitations.md` (late delivery, no check-in link, no airline rules).

**Done when:** a reminder fires on time in a test with a fake clock, is cancelled when the leg is
removed and moved when the time changes. Say plainly that nothing was checked on a device.

---

### Step 3: aviationstack adapter, cache and budget

**Recommended model:** Claude Sonnet  
**Effort:** High

- **Adapter.** `src/detour_api/adapters/aviationstack.py`, following `photon.py` and
  `wikimedia.py`: `httpx`, a timeout, the identifying User-Agent, one function
  `flight_status(carrier, number, date) -> FlightStatus | None`, and a parser into a strict model:
  - status, departure terminal and gate, estimated and actual times, delay in minutes;
  - arrival terminal, gate and baggage belt if given;
  - the provider's time zones;
  - `fetched_at`.

  Unknown values stay `None`.
- **Settings.** `DETOUR_AVIATIONSTACK_KEY` (`SecretStr`), base URL, timeout, daily and monthly
  budget. All are environment variables; `.env.example` gets the names only.
- **Budget.** A monthly reservation next to `reserve_call`, for example `reserve_call_monthly`, or
  a period argument. Reserve before calling, as today.
- **Cache.** Migration: `app.flight_status` keyed by (carrier, number, local departure date), with
  the parsed snapshot, `fetched_at` and `next_check_at`. It is user-facing data from a provider:
  stored as a source record with its licence, and **no foreign key into `geo`**.
- **Logging.** Redact `access_key=` in `logging.py`, with a test.
- **Tests.** Contract tests against the recorded fixtures of step 0; no network call in any test.
  Run `python tools/check_dependencies.py`.

**Done when:** the parser handles every recorded case (scheduled, active, landed, cancelled,
missing gate), the budget refuses the 96th call of a month, and the key never appears in a log line.

---

### Step 4: flight status on read (pull, no push)

**Recommended model:** Claude Sonnet  
**Effort:** High

- **Endpoint.** `GET /v1/trips/{id}/flights/{item_id}/status`, a member-only read authorised like
  the other trip reads. It returns the cached snapshot at once with `fetched_at`, plus:
  - `refreshable`, true within 6 h of departure, when the cache is older than 15 min and the budget
    allows;
  - `budget_exhausted_until` when the month's budget is spent.
- **Refresh.** `POST .../status/refresh` does one synchronous provider call (8 s timeout) under an
  advisory lock per flight, so two phones cause one call.
- **The trip read never waits on the provider.**
- **App.** The flight row shows a status chip, departure gate and terminal, the delay ("+35 min"),
  "updated 14:32 · aviationstack" and a Refresh action when allowed. Unknown values read "not known
  yet". Attribution per the terms. Errors use the existing "which dependency is down" pattern
  (Phase 9).
- **Generated client.** Regenerate the OpenAPI file and the client.

**Done when:** the endpoints and screens have API, component and accessibility tests, and the
budget-exhausted and provider-down states are shown.

---

### Step 5: background poller inside the API and change detection

**Recommended model:** Claude Opus  
**Effort:** High

- **Poller.** `src/detour_api/flights/background.py`, built like `images/background.py`:
  - started in the API's `lifespan` (`main.py`) as one asyncio task that wakes every 60 seconds;
  - single-flight through a Postgres advisory lock taken without waiting, so two processes never
    poll at once;
  - stopped cleanly on shutdown.
- **Each run:**
  - picks flights whose `next_check_at` has passed;
  - polls each once, within the budget;
  - compares with the last snapshot;
  - writes events to `app.flight_event`: gate assigned, gate changed, delay changed by 15 min or
    more, cancelled, diverted, departed, landed;
  - sets the next check from section 2.

  It is idempotent: a run that finds nothing due does nothing and makes no call.
- **Restarts and pauses.** Render can restart the service at any time, and the server sleeps if the
  UptimeRobot monitor stops. All state is in the database, so the poller picks up where it was.
  When several checks of one flight are overdue, it makes **one** call, not one per missed check,
  and does not send an alert for a moment already past (a departure gate after take-off, for
  example).
- **Fallback.** If the poller is not running, step 4 still works on read.
- **No new hosting.** No Supabase Cron, no `pg_net`, no internal endpoint or secret, and no second
  Render service. The poller uses the hours the API already runs.

**Done when:** tests cover the due-flight query, the scheduling table, the lock (a second run
returns at once), catching up after a pause with one call, change detection on recorded snapshots,
and the budget stop.

---

### Step 6: push notifications through FCM

**Recommended model:** Claude Sonnet  
**Effort:** High  
**Owner's part:** create a Firebase project. Add the Android app's `google-services.json` as a
GitHub secret, written into the build by the "Android APK" workflow (the repository is public, so
the file is not committed). Put a service-account key, limited to FCM, into Render's settings.

- **App.**
  - `getDevicePushTokenAsync()` gives the raw FCM token, so no Expo account or EAS project is
    needed.
  - `PUT /v1/me/devices/{id}/push-token` saves the token in `app.device_push_token`, which is
    deleted with the device (ADR 034, `DELETE /v1/me/devices/{id}`) and when FCM says it is
    invalid.
  - One switch under More: "Flight alerts on this phone".
- **Backend.**
  - After step 5 writes an event, send to the people ADR 037 names through FCM HTTP v1. This is a
    new pinned dependency for the OAuth token, checked by `tools/check_dependencies.py`.
  - Fixed templates only: "TP 1234 to Rome: gate changed to B12", "TP 1234 to Rome is delayed by
    35 minutes (new departure 10:40)", "TP 1234 to Rome is cancelled".
  - Each event is sent once.
  - Tapping opens the trip on that day.
- **Phones without Google Play services.** They get no push; the app says so where the switch is.

**Done when:** sending is tested with a fake FCM client, the token lifecycle is tested, and no
token or key appears in logs.

---

### Step 7: security and privacy review

**Recommended model:** Claude Opus  
**Effort:** High

Review steps 3 to 6 together, using the repository's `security-review` and `code-review` skills:

- the secret header;
- the key and token redaction;
- authorisation of the flight endpoints;
- what leaves the server: to aviationstack, flight number and date only, never a name or a booking
  code; to Google, a push token and the notification text;
- abuse limits for Refresh (`abuse.py`);
- the encrypted backup of the new tables (`docs/backups.md`);
- workflows that must never print the Firebase file.

Fix what is found, with tests.

---

### Step 8: documents, end-to-end flow, the owner's check

**Recommended model:** Claude Sonnet  
**Effort:** Medium

- Update `CLAUDE.md` (current state), `docs/data-model.md`, `docs/architecture.md`,
  `docs/privacy.md`, `docs/security.md`, `docs/deployment.md` (new secrets; the poller relies on the UptimeRobot monitor),
  `docs/android-release.md` (the Firebase file), `docs/known-limitations.md` (100 requests a month,
  gate coverage, no lookup ahead of time, no push without Google Play services) and
  `docs/test-plan-phase-9.md` (journeys for the owner).
- Add the flight leg and the check-in reminder to `e2e/screenshot-tour.yaml`.
- The owner checks on the phone: add a real flight of the next day, turn on the reminder and the
  alerts, see the status on the day, and confirm the reminder and at least one alert arrived.

---

## 4. Risks

- **The quota is tiny.** 100 requests a month is about 13 well-spaced flights. A month of heavy
  travel needs the Basic plan ($49.99 a month), which is a cost decision for the owner and an
  amendment to ADR 005.
- **Coverage.** Gates and estimated times depend on the airport and airline. Some flights will show
  only a status.
- **Terms change.** A free plan can change or end. The adapter interface is kept small, so another
  provider (AeroDataBox) can replace it under a new ADR.
- **Push depends on Google.** It needs FCM and Google Play services. The local check-in reminder
  does not.
- **Alerts depend on the server staying awake.** The UptimeRobot monitor keeps Render awake. If the
  monitor stops or Render restarts, polling pauses until the API runs again. Status on read (step 4)
  and the local check-in reminder (step 2) are not affected.
