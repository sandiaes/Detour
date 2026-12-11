# ADR 037 — Flight alerts: a poller inside the API and push through FCM

- **Status:** **Proposed** on 2026-12-09 (plan in
  [`../briefs/plan-flight-status-aviationstack.md`](../briefs/plan-flight-status-aviationstack.md),
  step 0). Nothing is built. The owner answered the questions on 2026-12-09 as recommended (see
  "Owner decisions"). **Accepted** on 2026-12-09, with ADR 036. **Step 5 (the poller and change
  detection) built on 2026-12-10**, tests only: see "Step 5 as built". **Step 6 (push through FCM)
  built on 2026-12-10**, tests only, no call ever made to FCM: see "Step 6 as built".
- **Date:** 2026-12-09
- **Verification:** ✅ Expo's push pages and Firebase's pages on FCM were read on 2026-12-09.
  `firebase.google.com` was first refused by this environment's network; the owner allowed it the
  same day. The Firebase Data Processing and Security Terms were not read; Firebase's terms page
  only names them.
- **Related:** [`035-flights-and-check-in-reminders.md`](035-flights-and-check-in-reminders.md),
  [`036-aviationstack-flight-status.md`](036-aviationstack-flight-status.md),
  [`034-people-devices-and-shared-trips.md`](034-people-devices-and-shared-trips.md) (people,
  devices, trip members), [`005-free-managed-hosting.md`](005-free-managed-hosting.md),
  [`022-destination-and-attraction-photos.md`](022-destination-and-attraction-photos.md) (the
  background resolver this poller copies), [`../deployment.md`](../deployment.md) ("Keeping it
  awake"), [`../security.md`](../security.md), [`../privacy.md`](../privacy.md)

## Questions for the owner (recommendations first; answered 2026-12-09, see "Owner decisions")

| # | Question | Recommendation |
|---|---|---|
| 1 | **Who gets alerts on a shared trip:** every member, or only the people marked as on the flight? | **Only the people on the flight, with everyone ticked by default.** A flight leg gets "Who's on this flight", listing the trip's members. Everyone is ticked when it is added, so for a couple flying together it is the same as "every member". Untick the partner when they fly on another day. This adds `travellers` (person ids) to ADR 035's flight object. |
| 2 | **Which alerts:** gate assigned, gate changed, delay of 15 min or more, cancelled, diverted, departed, landed? | **Gate assigned, gate changed, delay changed by 15 min or more (including "now on time"), cancelled, diverted.** Not departed and landed: the people on the flight know, and with question 1's default nobody else gets alerts. Each one costs nothing extra in calls; it is only about noise. |
| 3 | **Quiet hours?** | **None.** Alerts happen only from 3 h before departure until the arrival, and each one is about that flight. A 06:00 flight's gate change at 04:30 is exactly when it matters. Android lets the user mute the "Flight alerts" channel. |
| 4 | **Can the FCM service-account key go into Render's settings**, and the Android app's Firebase file (`google-services.json`) into a GitHub secret? | **Yes.** The service-account key goes in Render only (decision 11). The Firebase file is written into the build by the "Android APK" workflow and never committed, because the repository is public. It contains a client key that ends up inside the APK: see decision 12. |
| 5 | ~~Allow `firebase.google.com`~~ | **Done 2026-12-09:** the owner allowed the host; the pages are quoted under "What Firebase says". |
| 6 | **Push through FCM directly, or through Expo's push service?** | **FCM directly** (decision 8). The APK is built with `expo prebuild` and Gradle, with no Expo account or EAS project. Expo's service would add a second party that holds the tokens and the FCM key. |

## Owner decisions (2026-12-09)

All as recommended:

1. **Alerts go to the people on the flight**, chosen in "Who's on this flight", with every trip member
   ticked by default. ADR 035's flight object gains `travellers` when this is built.
2. **Alerts:** gate assigned, gate changed, delay changed by 15 min or more (including "now on time"),
   cancelled, diverted. **Not** departed or landed.
3. **No quiet hours.**
4. **The FCM service-account key goes in Render's settings**, and the Firebase file
   (`google-services.json`) in a GitHub secret, written into the build and never committed.
5. `firebase.google.com` was allowed on 2026-12-09; FCM's pages are quoted below.
6. **Push goes to FCM directly**, not through Expo's push service.

## Context

ADR 036 gives a flight's status on read. Alerts need two more things: **something that checks
flights while no one has the app open**, and **a way to reach a phone that is closed**.

- **The server is awake all the time.** An UptimeRobot monitor calls `/v1/health/ready` every 5
  minutes, so Render does not spin the API down. It uses 744 of the 750 free hours a month, so
  there is no room for a second Render service (`docs/deployment.md`, "Keeping it awake";
  `docs/known-limitations.md`). Render may still restart the service at any time.
- **The API already runs background work** in its own process: the photo resolver
  (`images/background.py`, ADR 022). It is single-flight through a Postgres advisory lock taken
  without waiting, idempotent, and resumable after a restart because its state is in the database.
- **A closed phone can only be woken by a push service.** On Android this is Firebase Cloud
  Messaging, and needs Google Play services.

### What the Expo documentation says (read 2026-12-09)

- <https://docs.expo.dev/push-notifications/sending-notifications/> ("Last updated: November 16,
  2026"): Expo's own service takes "an array of up to 100 message objects" at
  `https://exp.host/--/api/v2/push/send`, with a limit of "600 notifications per second per
  project". A ticket's `ok` "means that the message was received by Expo's servers, **not** that it
  was received by the user". "push receipts are cleared after 24 hours." On `DeviceNotRegistered`,
  "you should stop sending messages to the corresponding Expo push token". "On Android and iOS, the
  total payload must be at most 4096 bytes." "The Expo push notification service does not have an
  SLA".
- <https://docs.expo.dev/push-notifications/push-notifications-setup/> ("Last updated: November
  02, 2026"): "For Android, you need to configure **Firebase Cloud Messaging (FCM)** to get
  credentials". `projectId` "is used to attribute Expo push token to the specific project" (an
  Expo/EAS project). For iOS: "A paid Apple Developer Account is required to generate credentials."
- <https://docs.expo.dev/push-notifications/fcm-credentials/> ("Last updated: November 02, 2026"):
  Expo's service needs the FCM V1 service-account key uploaded to Expo; `google-services.json` "is
  required for your Android app to be registered with FCM", set as `expo.android.googleServicesFile`.
- <https://docs.expo.dev/push-notifications/sending-notifications-custom/> ("Last updated: November
  02, 2026"): without Expo's service, the app uses `getDevicePushTokenAsync` instead of
  `getExpoPushTokenAsync`, and the server posts to
  `https://fcm.googleapis.com/v1/projects/${FCM_PROJECT_NAME}/messages:send` with an OAuth2 access
  token.
- <https://expo.dev/pricing> (no date shown): "Expo and the Expo SDK are free and open source (MIT
  license)." The plan tables do not mention push notifications. **No price or free allowance for
  push is stated.**

### What Firebase says (read 2026-12-09)

Each Firebase page shows "Last updated 2026-12-09 UTC".

- **Price**, <https://firebase.google.com/pricing>: "Cloud Messaging (FCM)" is listed as
  "No-cost", among the "No-cost Products".
- **Quota**, <https://firebase.google.com/docs/cloud-messaging/throttling-and-quotas>: "The default
  quota of 600k messages per minute covers over 99% of FCM developers". Over the quota, FCM serves
  "HTTP status code 429 RESOURCE_EXHAUSTED". "Client errors (HTTP status code 400-499) are counted
  (excluding 429s)." "The limits discussed in this section are subject to change."
- **Time-to-live**, <https://firebase.google.com/docs/cloud-messaging/customize-messages/setting-message-lifespan>:
  "The value must be a duration from 0 to 2,419,200 seconds (28 days)". Without it, a message lasts
  "a maximum period of four weeks".
- **Priority**, <https://firebase.google.com/docs/cloud-messaging/customize-messages/setting-message-priority>:
  "FCM attempts to deliver high priority messages immediately even if the device is in Doze mode.
  High priority messages are for time-sensitive, user visible content." Normal priority, for a
  backgrounded app: "delivery may be delayed".
- **Tokens**, <https://firebase.google.com/docs/cloud-messaging/manage-tokens>: "For Android, when a
  registration has been inactive for 270 days, FCM considers it expired". Errors meaning an invalid
  or expired token: "UNREGISTERED (HTTP 404)" and "INVALID_ARGUMENT (HTTP 400)". The second counts
  only "if the payload is completely valid".
- **Authorisation**, <https://firebase.google.com/docs/cloud-messaging/send/v1-api>: "A short-lived
  OAuth 2.0 access token derived from a service account"; "request the scope
  https://www.googleapis.com/auth/firebase.messaging."
- **The key in `google-services.json`**, <https://firebase.google.com/docs/projects/api-keys>: "API
  keys restricted to Firebase services do not need to be treated as secrets, and it's safe to
  include them in your code or configuration files." Also: "All Firebase-provisioned API keys are
  automatically restricted", and "you should review and apply appropriate restrictions and limits to
  them."
- **Data**, <https://firebase.google.com/support/privacy>: "Firebase Cloud Messaging uses Firebase
  installation IDs to determine which devices to deliver messages to." "Firebase retains Firebase
  installation IDs until the Firebase customer makes an API call to delete the ID".
- **Terms**, <https://firebase.google.com/terms>: Cloud Messaging is under the "Google APIs Terms of
  Service" and the "Firebase Data Processing and Security Terms". The Google APIs Terms
  (<https://developers.google.com/terms>, "Last modified: November 9, 2021") require: "You will
  provide and adhere to a privacy policy for your API Client that clearly and accurately describes
  to users of your API Client what user information you collect". Detour's is `docs/privacy.md`. The
  governing law is California.
- **Message size:** not found on the Firebase pages read. Expo's page gives "at most 4096 bytes",
  and Detour's alerts are far smaller.

## Decision

### 1. The poller

1. **Inside the API process.** `flights/background.py` runs one asyncio task, started in the API's
   `lifespan` (`main.py`) and stopped cleanly on shutdown. It wakes **every 60 s**. Each run first
   takes a Postgres advisory lock **without waiting** (a fixed key, one per database). If the lock is
   held, the run simply ends, so two processes never poll at once. There is no new hosting: no
   Supabase Cron, no `pg_net`, no internal endpoint or secret, and no second Render service.
2. **One run.** Pick the `app.flight_status` row (ADR 036) whose `next_check_at` has passed. Only
   flights held by a leg of a trip that is not past are considered, oldest due first, ties broken by
   key. Make **at most one provider call per run**: with ADR 036's 60 s spacing, the next due flight
   waits one minute. Save the snapshot, detect changes (decision 4), write the events, send them
   (decision 9), and set the next check from ADR 036's schedule. A run that finds nothing due does
   nothing and makes no call.
3. **Restarts and pauses.** All state is in the database, so a restarted API carries on. When
   several checks of one flight are overdue (the API was down, or the server slept because the
   monitor stopped), the poller makes **one** call, not one per missed check, and plans the next check
   from now. **No alert is sent for a moment already past:** a gate alert after the actual or
   estimated departure, or a delay alert after departure, is recorded but not sent. If the poller
   is not running, status on read (ADR 036) and the check-in reminder (ADR 035) still work.

### 2. Changes and events

4. **Change detection** compares the new snapshot with the last one and with what was last
   **alerted**:
   - `gate_assigned`: a departure gate where there was none;
   - `gate_changed`: a different departure gate;
   - `delay_changed`: the departure delay differs by **15 minutes or more** from the last alerted
     delay (0 at the start), so "now on time" is an alert too;
   - `cancelled`, `diverted`: the status became that value;
   - departed and landed are **not** alerted (owner decision 2); they show on read.

   Terminal changes ride along in the gate texts. The arrival gate and baggage belt are shown on
   read, not alerted.
5. **Stored once, sent once.** `app.flight_event` (flight key, kind, value, detected_at) is unique
   on (flight key, kind, value), so a repeated snapshot writes nothing new.
   `app.flight_alert_delivery` (event, device, sent_at, result) is unique on (event, device), so a
   restart in the middle of sending never sends twice. Both are deleted with their
   `app.flight_status` row (7 days after arrival, ADR 036).

### 3. Who receives what

6. **Recipients** (owner decision 1): the people in the leg's `travellers` who are
   members of the trip (ADR 034), then each of their devices that has a push token and "Flight
   alerts on this phone" switched on. A person who leaves a trip stops receiving its
   alerts at once.
7. **Per phone switch.** More, "Flight alerts on this phone": off until turned on. Turning it on
   creates the "Flight alerts" channel, asks for `POST_NOTIFICATIONS` if not yet allowed (ADR 035,
   decision 11), gets the token and sends it to the server. Turning it off deletes the token on the
   server. On a phone without Google Play services, the switch is disabled with "This phone cannot
   receive alerts: it has no Google Play services. Status still shows in the trip."

### 4. Push

8. **FCM HTTP v1, sent by the backend directly** (question 6). The app gets the raw FCM token with
   `getDevicePushTokenAsync()`. The backend posts each message to
   `https://fcm.googleapis.com/v1/projects/<project>/messages:send` with an OAuth2 access token made
   from the service-account key, with the scope `https://www.googleapis.com/auth/firebase.messaging`.
   The token is cached until shortly before it expires. The library
   that signs the OAuth request is chosen at build, pinned, and checked by
   `tools/check_dependencies.py`. FCM gets an adapter like the others: a timeout, a daily budget
   counter in `app.provider_usage` (`fcm`, a ceiling of 200 a day), the circuit breaker, and no
   calls from tests, CI or the app.
9. **The message.** A notification with a title and body from the templates below, plus data with
   the trip id and day, so that tapping it opens the trip on that day. Android channel
   "flight-alerts", **high priority** (time-sensitive and visible, as Firebase describes it). The
   time-to-live is set so an alert expires when it no longer matters: gate and delay alerts at the
   departure, cancelled and diverted alerts 12 h after the scheduled departure. All are well inside
   FCM's 28 days.
   Nothing else is in the payload: no person's name, no booking, no trip name.
10. **Push tokens.** `app.device_push_token` (device id, token, platform, updated_at), one per device
    (ADR 034's devices). `PUT /v1/me/devices/{id}/push-token` and `DELETE` work only for the
    caller's own device. A token is deleted when its device is removed
    (`DELETE /v1/me/devices/{id}`), when the switch is turned off, and when FCM answers
    `UNREGISTERED` (404), or `INVALID_ARGUMENT` (400) for a message that is otherwise valid. FCM
    expires a token after 270 days without contact. The app sends the token again at start if it changed. Tokens are never
    logged: the redaction in `logging.py` gains them, with a test.

### 5. Keys and files

11. **Server side:** `DETOUR_FCM_PROJECT_ID` and `DETOUR_FCM_SERVICE_ACCOUNT_JSON` (`SecretStr`),
    in **Render's settings only** (question 4). Use a service account limited to sending FCM
    messages; Expo's page names the role "Firebase Cloud Messaging API Admin". Without them, alerts
    are off and the switch says "Alerts are not set up on the server".
12. **App side:** the Firebase file goes in the GitHub secret `DETOUR_GOOGLE_SERVICES_JSON`. The
    "Android APK" workflow writes it to disk before `expo prebuild`, never prints it, and deletes it
    after the build. `app.json` points `expo.android.googleServicesFile` at that path. The file
    contains a Firebase **client API key**, which ends up in the APK. Firebase says a key
    "restricted to Firebase services" does not need to be treated as a secret. `docs/security.md`
    2.1 ("There are none") is amended to name it and to say why it is not a secret. The owner checks
    in the Google Cloud console that its API restrictions list only Firebase APIs.

### 6. Texts (fixed templates, English)

13. Title: "Flight update". `{flight}` is "TP 1234" (or "your flight" without a number); `{city}` is
    the leg's To name. Every body ends with "· aviationstack" (ADR 036, decision 17).

    | Code | Body |
    |---|---|
    | `FLIGHT_GATE_ASSIGNED` | "{flight} to {city}: gate {gate}" (with a terminal: "terminal {terminal}, gate {gate}") |
    | `FLIGHT_GATE_CHANGED` | "{flight} to {city}: gate changed to {gate} (was {old_gate})" |
    | `FLIGHT_DELAYED` | "{flight} to {city} is delayed by {minutes} min" (with a known time basis, ADR 036 decision 12: "…, new departure {time} {departure city} time") |
    | `FLIGHT_DELAY_REDUCED` | "{flight} to {city}: delay now {minutes} min" |
    | `FLIGHT_ON_TIME` | "{flight} to {city} is now expected on time" |
    | `FLIGHT_CANCELLED` | "{flight} to {city} is shown as cancelled. Check with your airline." |
    | `FLIGHT_DIVERTED` | "{flight} to {city} is shown as diverted. Check with your airline." |

    No other wording, no generated text (hard constraint 1). Gates and terminals are shown as the
    provider gives them (at most 4 characters, ADR 036).
14. **No quiet hours** (owner decision 3).

### 7. Privacy and documents

15. **What leaves the server:** to Google, a push token, the notification text (flight number,
    destination name, gate, delay) and the trip id and day. *(As built, step 7 review: the delay text
    also names the departure, and the data carries the leg's id and the template's code; see "Step 7
    review".)* On the phone, Firebase keeps an
    installation id "until the Firebase customer makes an API call to delete the ID": when a device
    is removed, the server cannot delete it, and the privacy text says so. `docs/privacy.md` says all
    this (the Google APIs Terms require a privacy policy) and says that alerts are off until
    switched on. `docs/backups.md` includes the new tables. `docs/deployment.md`
    names the new settings and says that alerts depend on the UptimeRobot monitor.

### 8. Build order (steps 5 to 7 of the plan)

1. **Poller and change detection** (step 5): the task, lock, due query, one call per run, catch-up,
   change detection on fixture snapshots, events. Tests with a fake clock and a fake provider. A
   second run returns at once while the lock is held.
2. **Push** (step 6): tokens and endpoints, the switch, the FCM adapter with a fake FCM client,
   send-once, token removal on "unregistered", the templates, the APK workflow change.
3. **Review** (step 7): secrets, redaction, authorisation, what leaves the server, workflows that
   must never print the Firebase file.

## Step 5 as built (2026-12-10)

Built, **tests only**: the poller and change detection (`flights/background.py`,
`flights/schedule.py`, `flights/changes.py`, `flights/tracking.py`) and migration `0031`. **No call
was ever made to aviationstack** (a `MockTransport` serves records built from the documentation's
example), nothing was run on Render, and migration `0031` has not run in production. Nothing is
sent to a phone: `app.flight_event` holds the alerts for step 6. Choices the build made where this
ADR, ADR 036 or the plan left a detail open (the owner may change any):

1. **The task.** `FlightPoller` is started in `lifespan` when there is a database, a key
   (`AviationstackClient.enabled`) and `DETOUR_FLIGHT_POLLER_ENABLED` is true (the default). It
   runs once at start, then every 60 s, each run in a worker thread (`asyncio.to_thread`), and on
   shutdown it waits up to 20 s for the run in progress, then cancels. It never starts in tests
   unless a test asks (`create_app(flight_poller=True)`). A run that raises is logged by class only
   and the task carries on.
2. **The lock.** `pg_try_advisory_lock(37037037)` on a connection of its own in autocommit mode
   (no transaction left open while the provider is asked), released at the end of the run. A
   second run, in this process or another, gets `None` at once and makes no call.
3. **Which flights.** There is no row to pick until a flight was first asked about, so the run does
   not read `next_check_at`; it works the due flights out from the legs each time: every flight
   leg of a trip whose status is `active`, on a local date from two days before to one day after
   today (UTC), with an airline code, a number, a start time and a departure zone. A flight held
   by several legs (the partner's trip) is one flight, timed by the earliest of them. A leg with no
   start time or no departure zone has no moments and is never polled (Refresh refuses it too,
   `no_departure`). The due flights are sorted by their oldest check, ties by key, and **one** is
   asked per run.
4. **The schedule** (`flights/schedule.py`) is ADR 036's six checks, computed from the expected
   departure and arrival: the provider's actual or estimated times when the time basis is known
   (ADR 036 decision 12), else the leg's own times moved by the provider's delay in minutes, else
   the leg's. **A check is satisfied by any answer at or after its moment**, whoever asked: the
   next check is the first moment later than the last time the flight was asked about. So:
   - overdue checks after a pause cost **one** call, and the next check is planned from then;
   - a "Refresh now" satisfies the checks it overtakes (it now writes `next_check_at` too);
   - a delay moves the checks still to come: a flight 20 minutes late is looked at again 40 and 10
     minutes before its new departure;
   - **at most six scheduled calls a flight** (`app.flight_status.polls`), however its estimates
     move, which is what ADR 036 counted the budget on; refreshes are not counted there;
   - nothing more after `cancelled` or `landed` (ADR 036 decision 8);
   - a flight whose last check is more than 6 hours past is history and is not caught up.
5. **One attempt per check** (ADR 036 decision 9). A call that was made and got no answer (timeout,
   network, an HTTP error, an unreadable body, the provider's quota, rate-limit or credential
   errors) is recorded with `last_attempt_at` and counts as one of the six: the check is spent and
   the next is planned. A row that never had an answer is `result = 'pending'` (no `fetched_at`),
   and reads as "never fetched". A refusal before any call (the pacing, the breaker, another call
   in flight, the budget) changes nothing, and the check stays due. Before asking, the run checks
   `problem()` (no key, a stopped key, the quota, the breaker) and makes no call then.
6. **Change detection** compares the snapshot with the flight's **earlier events**, not with the
   previous snapshot: the last gate recorded, the last delay recorded (0 at the start) and the
   statuses already seen. A gate missing from one answer and back in the next is not news; a delay
   that creeps up 10 minutes at a time is recorded once it is 15 minutes from the last one.
   `departed` (status `active`) and `landed` are written with `alert = false` (owner decision 2);
   the plan's text listed them among the events. "Left" for decision 3 is: the provider says
   `active`, `landed` or `diverted`, or the expected departure has come. A cancellation or diversion
   seen more than 12 hours after the scheduled departure is recorded without an alert (decision 9's
   expiry). "Refresh now" goes through the same code, so a gate first seen by a refresh is not
   "assigned" again by the poller.
7. **`app.flight_event` is unique on (flight, kind, snapshot time)**, not on (flight, kind, value)
   as decision 5 says: with the value in the key, a gate that goes D11, D14 and back to D11, or a
   delay that comes back to 35 after being cut, would never be recorded the second time. Storing
   the same snapshot twice writes nothing twice; the memory of decision 4 keeps a repeated answer
   from writing a new event. Columns: kind, value (new gate, or delay in minutes), previous,
   terminal (for the gate texts), `observed_at` (the snapshot's `fetched_at`), `detected_at`,
   `alert`. It cascades from its `app.flight_status` row. `app.flight_alert_delivery` is step 6.
8. **Retention, now enforced.** Each run deletes the rows past `retain_until` (7 days after the
   arrival) and the rows no leg of any trip refers to any more (ADR 036 decision 7), with their
   events.
9. **Logs.** The run logs only counts and the outcome (`flight_poller_checked`, `_unavailable`,
   `_budget_exhausted`, `_failed` with the error's class): no flight code, no trip, nothing the
   provider wrote.
10. **The budget stop** is the adapter's (95 in any 31 days for the poller, 20 a day): a run that
    meets it makes no call and reports `budget`, the flight stays due, and "Refresh now" still has
    its five.

## Step 6 as built (2026-12-10)

Built, **tests only**: push through FCM HTTP v1 (`adapters/fcm.py`, `flights/alerts.py`), migration
`0032`, the token endpoints, "Flight alerts on this phone" under More, the traveller picker and the
APK workflow's Firebase file. **No call was ever made to FCM or to Google's token endpoint** (a
`MockTransport` and a fake sender stand in), nothing was run on Render or on a phone, and migration
`0032` has not run in production. Choices the build made where this ADR or the plan left a detail
open (the owner may change any):

1. **OAuth with `cryptography`, not `google-auth`.** The service-account key signs an RS256 JWT
   (`cryptography==51.0.1`, one new pinned dependency; not an AI library, `tools/check_dependencies.py`
   passes) that `httpx` exchanges at the token URL for a one-hour access token, kept in memory until
   five minutes before it expires. `google-auth` would have pulled in `requests`, `pyasn1` and
   others for the same twenty lines. The key's text is parsed once; a bad key reads as "no push",
   and neither the key nor a token reaches a log or an exception message.
2. **Two new tables** (migration `0032`). `app.device_push_token` (one row per device, the raw FCM
   token, deleted with the device by `ON DELETE CASCADE`, when the phone is signed out or removed,
   and when FCM says it is invalid) and `app.flight_alert_delivery` (one row per event and device).
   A token is unique: saving it for a second device removes it from the first (a reinstalled
   phone).
3. **Endpoints.** `PUT` and `DELETE /v1/me/devices/{id}/push-token` (204) for **this phone only**
   (403 `own_device_only` for another device of the person: a token is the phone's own).
   `GET /v1/me` gives each device `push_enabled`; the switch's state is whatever the server says,
   nothing is kept on the phone. `GET /v1/config` gives `flight_alerts_available` (the server has a
   working key); when it is false the switch says "Alerts are not set up on the server".
4. **Send at most once.** Before sending, the server inserts the `(event, device)` row with result
   `sending` (the claim); only the insert that wins sends. The result is then `sent`, `unregistered`,
   `invalid`, `expired`, or `failed` for a temporary failure, which is tried again at the next sweep
   up to three attempts, then dropped. A crash between the claim and the answer loses that one alert
   rather than sending it twice (owner decision 2 prefers a missing alert to a repeated one; listed
   in `docs/known-limitations.md`). A refusal before any request (no key, budget, breaker) releases
   the claim, so the alert is sent when sending works again.
5. **When it runs.** A sweep after each poller run, and after "Refresh now" (a background task of
   the response); it takes the events with `alert = true` detected in the last 24 hours that have
   no row for a device yet, so a restart or a pause loses nothing and sends nothing twice. It never
   raises into the poller or a response (`deliver_safely` logs the error's class only).
6. **Who gets it.** The people in the leg's `travellers` who are members of the trip, each with
   every device that has a token and is not signed out; a person is counted once per flight even if
   the flight is on two legs. **`travellers` is new on the flight object** (a list of person ids, at
   most 20, `null` = every member of the trip, as owner decision 1 chose), edited in the leg form as
   "Who's on this flight" on a shared trip and stripped from trip files (`as_entered()`), because a
   person id means nothing in someone else's trip.
7. **Texts** are the ADR's templates, each ending " · aviationstack" (decision 4): "TP 1234 to Rome:
   gate changed to B12 (was A4)", "...: terminal 1, gate B12" for a new gate, "TP 1234 to Rome is
   delayed by 35 min, new departure 10:40 Lisbon time", "...: delay now 20 min", "...is now expected on
   time", "...is shown as cancelled. Check with your airline." and "...diverted". The new departure
   clock is given only when the provider's time basis is known (ADR 036 decision 12); otherwise the
   delay alone. The title is "Flight update". The message's data (`kind`, `trip_id`, `day`,
   `item_id`, `code`) opens the trip on that day when tapped; the day is the item's day index.
8. **FCM errors.** 404 `UNREGISTERED`, 400 `INVALID_ARGUMENT` and 403 `SENDER_ID_MISMATCH` delete the
   token; 401 drops the cached access token and counts as temporary; 429 and 5xx are temporary and
   open the breaker; 403 for any other reason (the API is off for the project, the account lacks
   the role) stops sending until the server restarts, the circuit's "stopped" state, and
   `problem()` says so. The daily budget is 200 sends (`app.provider_usage`, key `fcm`), reserved
   before each request.
9. **The phone.** The raw FCM token from `getDevicePushTokenAsync()`; no Expo account, no EAS. The
   phone is registered with Firebase **only after the user turns the switch on**: turning it on
   creates the `flight-alerts` channel (high importance), asks for the notification permission if
   it was not given, takes the token and `PUT`s it. At each start, a phone whose server row says
   "on" sends its token again, and again when Firebase rotates it.
10. **No Google Play services.** The app cannot know before asking: Android's availability check is
    native code the app does not have, and asking for a token registers the phone with Firebase,
    which must not happen before the user opts in. So the first attempt tells (the token call fails
    with `MISSING_INSTANCEID_SERVICE` or a Play services message); the row then says "This phone
    cannot receive alerts: it has no Google Play services. Status still shows in the trip." and
    stays off for the session. A failure that looks like a lost connection is not taken for this.
11. **The build.** `app.config.js` adds `android.googleServicesFile` only when
    `DETOUR_GOOGLE_SERVICES_FILE` names a file that exists. The "Android APK" workflow writes the
    secret `DETOUR_GOOGLE_SERVICES_JSON` to the runner's temporary folder (checked as JSON, never
    printed), exports the path, and deletes the file (and any copy under `android/app`) after the
    build even when it failed; the file is not in the uploaded artifact, and `google-services.json`
    is in `.gitignore`. Without the secret the APK builds as before, with a warning, and its switch
    says alerts are not set up in this build.
12. **Logs.** A push token, an access token, a JWT and a private key are scrubbed by shape in
    `logging.py` (in addition to the key names); the adapter logs a status and a well-formed error
    code only; a test sends a token, a key and a JWT through every failure path and searches the logs
    and exception texts for them.

**Not verified:** that a tap on a notification Android shows from the push message (the app was
closed) reaches the trip; the code reads the message data from both places Expo puts it, and the
test uses a fake of the library. That the alerts channel's sound and priority are what a phone
does. Both need a phone.

**The owner's part, in this order:** create a Firebase project; add the Android app (package
`io.github.sandiaes.detour`, as in `app.json`) and download `google-services.json`; put its whole text in the
GitHub secret `DETOUR_GOOGLE_SERVICES_JSON`; create a service account limited to sending FCM
messages (a role or custom role with only the permission to send; read Google's current role names
in the console, they were not checked here), download its key, and put the key's JSON in Render as `DETOUR_FCM_SERVICE_ACCOUNT_JSON` and the project id as
`DETOUR_FCM_PROJECT_ID`; restrict the key in `google-services.json` to the Android app in Google
Cloud's console (`docs/security.md`); run migration `0032`; build the APK again.

## Step 7 review (2026-12-11): security and privacy of steps 3 to 6

Reviewed with the repository's `security-review` and `code-review` skills, steps 3 to 6 together
(ADR 036 and this ADR), tests only. What was checked, what was found and what changed:

| Item | Finding | Change |
|---|---|---|
| The secret header | `docs/security.md` named "a secret header the owner's build sends" as the next step against strangers using the API. The APK is uploaded as an artifact of a public repository, so a header built into it is readable by anyone who downloads it: it would not protect the provider budget | None added. The budget is protected by the list of people below, which a stranger cannot join; `docs/security.md` says why |
| Key and token redaction | Passes: the aviationstack key is only in the query string and every failure is raised outside the `except` that holds the URL; FCM logs only a reason, a status and a well-formed code; `logging.py` scrubs `access_key=`, Bearer, `ya29.`, JWTs, PEM keys and FCM tokens; the push token is a `SecretStr`, never returned or logged | None |
| Authorisation of the endpoints | Passes: status and refresh check trip membership and that the item is a flight of that trip (404 otherwise); a phone sets or deletes only its own push token (403 `own_device_only`); alerts go only to people who are members when sent, and a `travellers` id that is not a member is ignored | None. A token saved by a second phone is taken from the first (accepted, `docs/security.md` 2.3b) |
| Strangers and the shared flight | **Found:** anyone who registers could add the owner's flight to a trip of their own. Their leg, if it left earliest, was the one the poller used (its departure airport for `dep_iata`, its time for whether a change is still alerted), their Refresh could spend the calls, adding about 16 flights spent the poller's 95, and the shared cache told them whether someone here held a flight | **`DETOUR_FLIGHT_STATUS_PERSON_IDS`** (`flights/access.py`): when set, only trips one of the listed people is a member of are polled, refreshed, read from the cache and alerted; any other trip reads "not set up" (503 `not_set_up` on refresh, before anything is asked). Empty means every trip, as before, and the API logs `flight_status_open_to_every_trip` at start |
| Abuse limits for Refresh (`abuse.py`) | **Found:** only the general 300 a minute per installation | A bucket of its own: 6 an hour per installation, burst 3 (`DETOUR_FLIGHT_REFRESHES_PER_HOUR`, `DETOUR_FLIGHT_REFRESH_BURST`) |
| What leaves the server | To aviationstack: the key, `flight_iata` and `dep_iata`; no date, name or booking code. To Google: as decision 15, but **the privacy notice understated it** (the departure name in the delay text, the leg's id and the code in the data) | `docs/privacy.md`, decision 15 and the adapter's docstring now list every field; the aviationstack row of `docs/privacy.md` no longer says a call is made when a status is opened |
| Encrypted backup of the new tables | Passes: the daily dump is the whole `app` schema (the four new tables included), encrypted with AES-256 before upload, the row counts too | None |
| Workflows and the Firebase file | Passes: written with `printf` to the runner's temporary folder from the secret, checked as JSON with its errors discarded, deleted with `if: always()`, never printed; only `out/` (the APK and its badging) is uploaded. The APK itself carries the file's values, as every Firebase app does: restricting that API key stays an owner step | None |

Tests: `test_refresh_now_has_a_small_bucket_per_phone`, `test_an_over_eager_refresh_gets_429`,
`test_with_a_people_list_a_strangers_flight_reads_as_not_set_up`,
`test_with_a_people_list_only_their_trips_decide_what_is_polled`,
`test_with_a_people_list_a_strangers_copy_of_the_flight_is_not_told`.

**Owner's part:** set `DETOUR_FLIGHT_STATUS_PERSON_IDS` on Render (your Person line and your
partner's, More, Settings) before the aviationstack key (`docs/deployment.md`).

## Alternatives

| Alternative | Why not |
|---|---|
| **Expo's push service** | Needs an Expo/EAS project id and the FCM key uploaded to Expo: a second party holding tokens and a key. No SLA, no stated price. FCM is needed underneath anyway. |
| **A second Render service (worker or cron)** | No free hours left (744 of 750 used). A paid worker is an amendment to ADR 005. |
| **Supabase Cron or `pg_net` calling an internal endpoint** | A second scheduler and a shared secret for something the always-awake API can do itself. |
| **A scheduled GitHub Actions workflow** | The keys would also have to live in GitHub, and Actions already stopped starting jobs once (2026-11-15, minutes used up). How punctual a schedule is was not checked. |
| **The phone polls in the background** | Android limits background work, and it would duplicate calls per phone against a 100-a-month budget. |
| **ntfy or UnifiedPush** (no Google Play services) | Another provider or a self-hosted server: not needed for the owner's phones. Kept in mind if a phone without Play services matters. |
| **E-mail or SMS alerts** | New providers, and Detour has no e-mail addresses (ADR 034). |
| **Data-only messages, with the text built on the phone** | Google would see less, but Android may not run the app to build it in time. Revisit if the text sent to Google is a concern. |

## Consequences

- Detour can tell the people on a flight about gate changes, delays, cancellations and diversions,
  within the budget of ADR 036 and while the server is awake.
- A second provider (FCM, no-cost, 600k messages a minute) and a second secret on Render. A
  build-time secret in GitHub. A client key inside the APK, which Firebase says is not a secret when
  restricted to Firebase services.
- Push depends on Google Play services and on the server staying awake. If the UptimeRobot monitor
  stops or Render restarts, alerts pause and catch up with one call per flight. Status on read and
  the check-in reminder are not affected.
- Three new `app` tables (`flight_event`, `flight_alert_delivery`, `device_push_token`), deleted on
  the same schedule as the flight's status, or with the device.
- iOS later: FCM can carry iOS alerts only with Apple credentials, and Expo says those need "A paid
  Apple Developer Account". The iOS build (owner's order) must decide that separately.

## Step 8 as built (2026-12-11, documents and the owner's check)

Tests and documents only; no code, API or migration change. Updated: `CLAUDE.md`, `docs/architecture.md`
(section 4.6, "Flights"), `docs/android-release.md` (the Firebase file, section 1 step 4),
`docs/known-limitations.md` (gate coverage, no lookup ahead of time, the monthly ceiling, the checks
nobody has run), `docs/test-plan-phase-9.md` (section 3a, journeys F1 to F9 for the owner). Already
current from steps 3 to 7: `docs/data-model.md` (3.6a to 3.6c), `docs/privacy.md`, `docs/security.md`,
`docs/deployment.md` (the secrets, `DETOUR_FLIGHT_STATUS_PERSON_IDS`, the poller relying on the
UptimeRobot monitor). The screenshot tour gained the flight form, the reminder question, the
notification prompt and the alerts switch (screens 31 to 36), and its stale Explore step now taps the Map tab; it
has not been run.

**Owner's check: not done.** The real-flight journey (a flight of the next day, the reminder, the
alerts, the status on the day) needs the owner's phone, the Firebase project and the aviationstack key;
nothing here was run against a device, aviationstack or Google. Record the result of F1 to F9 in the
test plan and, for a failing row, below. Open questions the check settles: the time basis of the
provider's clocks (ADR 036 decision 12), how far ahead `/v1/flights` reaches, the billing-month start.

**Owner's check results:** _none yet._
