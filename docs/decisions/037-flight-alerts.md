# ADR 037 — Flight alerts: a poller inside the API and push through FCM

- **Status:** **Proposed** on 2026-12-09 (plan in
  [`../briefs/plan-flight-status-aviationstack.md`](../briefs/plan-flight-status-aviationstack.md),
  step 0). Nothing is built. The owner answered the questions on 2026-12-09 as recommended (see
  "Owner decisions"). **Accepted together with ADR 036**, because alerts need its status.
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
    destination name, gate, delay) and the trip id and day. On the phone, Firebase keeps an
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
