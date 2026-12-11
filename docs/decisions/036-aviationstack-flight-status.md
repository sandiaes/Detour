# ADR 036 — aviationstack as the flight-status provider

- **Status:** **Accepted** on 2026-12-09 by the owner (see "Owner decisions"). The owner treats
  Detour as **personal use** of the Free plan and chose not to write to apilayer. The contract's
  "testing and evaluation" wording stays recorded as a known risk (decision 19). Written as
  **Proposed** the same day (plan in
  [`../briefs/plan-flight-status-aviationstack.md`](../briefs/plan-flight-status-aviationstack.md),
  step 0). **Step 3 is built (2026-12-10; "Step 3 as built" below): the adapter, the rolling budget
  window, the cache table and the log redaction, checked by tests against the documentation's
  examples only. No call has ever been made to aviationstack.** **Step 4 is built (2026-12-10; "Step 4
  as built" below): status on read and "Refresh now", checked by tests only (a mock provider, a real
  database, a fake phone); the only caller of the adapter is "Refresh now".**
- **Date:** 2026-12-09
- **Verification:** ◐ **Partly verified.** Pages read on 2026-12-09 are listed under "Sources".
  `apilayer.com` was first refused by this environment's network; the owner allowed it the same
  day. Its `/terms` and `/privacy` answer 404, and its home page's "Terms" and "Privacy policy" links
  lead to the Idera pages read below, so there are no other APILayer terms to read. No call was made to the API: the owner chose to skip
  the hand-made calls of step 0, so everything below comes from documentation, not from responses.
- **Related:** [`035-flights-and-check-in-reminders.md`](035-flights-and-check-in-reminders.md),
  [`037-flight-alerts.md`](037-flight-alerts.md), [`005-free-managed-hosting.md`](005-free-managed-hosting.md),
  [`007-licence-apache-2.md`](007-licence-apache-2.md) (the repository is public),
  [`../api-evaluation.md`](../api-evaluation.md) section 16, [`../security.md`](../security.md)

## Questions for the owner (recommendations first; answered 2026-12-09, see "Owner decisions")

| # | Question | Recommendation |
|---|---|---|
| 1 | **May the Free plan be used for Detour in everyday use?** The pricing page says Free is "Personal use" and "Non-Commercial Use". The FAQ says the Free plan is for trying the API out. The APILayer Master SaaS Subscription Agreement, section 16, says free use ("Freeware") is "solely for Customer's own testing and evaluation purposes". No page defines "non-commercial". | **Ask apilayer in writing** from your own e-mail (the API's error messages name `support@apilayer.com`; the Free plan has "No Support", so an answer is not guaranteed): "Can a personal app with no revenue, used by two people and not published in any store, use the Free plan to check about 15 flights a month?" Until a written yes: build step 3 against the fixtures only and **do not put the key in Render**. If the answer is no, choose between the **Basic plan** ($49.99 a month, an amendment to ADR 005) and **stopping after ADR 035** (flights and reminders, no status). CLAUDE.md rule 4: "A free trial is not a free tier." |
| 2 | **Can the aviationstack key go into Render's settings?** | **Yes, only there**, as `DETOUR_AVIATIONSTACK_KEY` (decision 12). It is not needed in GitHub: no workflow calls aviationstack. |
| 3 | **The budget:** six checks per flight with the first at 3 h before departure, at most 95 polled calls in **any 31 days** and 5 kept for "Refresh now" (decision 6). The brief proposed seven checks, the first at 26 h. | **Six checks, a rolling 31 days.** The documentation does not say how far ahead `/v1/flights` returns a flight, so a 26 h check could spend a call for nothing. Also, the billing month's start is not stated, and a rolling 31-day cap stays under 100 whatever day aviationstack's month starts on. About 15 flights in any 31 days. |
| 4 | ~~Allow `apilayer.com`~~ | **Done 2026-12-09:** the owner allowed the host. It holds no further terms (see "Verification"). |

## Owner decisions (2026-12-09)

1. **Personal use, no e-mail to apilayer** (not the recommendation; owner, 2026-12-09: "Lets consider
   this app is personal use and skip the email to aviationstack. We wont go over the 100 request
   anyway."). Detour uses the **Free plan** as an app for the owner and their partner, with no
   revenue and not in any store. The key may go into Render when the build reaches step 3 or 4.
2. **The aviationstack key goes in Render's settings only.**
3. **Six checks per flight, at most 95 polled calls and 5 refreshes in any 31 days** (decision 8).
4. `apilayer.com` was allowed on 2026-12-09 and holds no further terms.

## Context

ADR 035 puts flights in the plan with their airline code, flight number, airports and time zones.
Status (gate, terminal, delay, cancellation) has to come from a provider. In the session of
2026-12-09, the owner chose aviationstack over FlightStats (Cirium), AeroDataBox and FlightAware.
Aviationstack is the only one of the four with a plan at $0 (brief, section 1). This ADR records
what aviationstack's official pages say and how Detour would use it within CLAUDE.md's provider
rules: an ADR citing the terms with the date read, an adapter with a fallback, a timeout, caching,
a budget counter and an identifying User-Agent, never called from tests, CI or the app.

## The terms (read 2026-12-09)

Verbatim quotes, with the page each comes from. The full list of pages is under "Sources".

### Plans and quota

- Free, from <https://aviationstack.com/pricing> (same content as `/product`): "$0 per month";
  "Personal use"; "100 Requests"; "No Support"; "Non-Commercial Use"; "Real-Time Flights";
  "HTTPS Encryption".
- Basic: "$49.99 per month or $44.99 if billed yearly"; "10,000 Requests"; "Commercial Use";
  "Historical Flights", "Flight Schedules", "Future Flight". Overage "+ 0.019996 each".
- From <https://aviationstack.com/faq>: "it's free for 100 requests per month". On what counts:
  "Each time the aviationstack service is used to deliver aviation data, one API request is made."
  And: "In the event that an error should occur, your request does not count towards the monthly
  volume." On the Free plan's purpose: it is for implementing the API and trying it out, and a
  paid plan is needed "As soon as your use of the API requires a commercial license and a more
  advanced set of functionalities".
- Over the quota: the FAQ says users are notified at 75 %, 90 % and 100 % and "Once 100% is reached,
  overage fees will apply to ensure uninterrupted service". The overage table lists only Basic,
  Professional and Business. The API's own error list has `429 usage_limit_reached`: "Your monthly
  usage limit has been reached. Please upgrade your Subscription Plan." What happens on Free at 100
  is therefore **not settled**. Detour's own cap (decision 6) never reaches 100.
- **When the month starts is not stated** on any page read: the pages say "monthly" and nothing
  more.

### What the contract says about free use

The APILayer **Master SaaS Subscription Agreement** (PDF linked from
<https://www.ideracorp.com/legal/APILayer>, version "082523ns"; contracting party "Apilayer Data
Products GmbH, a company organized under the laws of the Republic of Austria"). Read in full from the
PDF's text on 2026-12-09.

- Section 16(a): "Apilayer may from time to time make the SaaS Service generally available to its
  customers at no charge for certain limited purposes and/or limited number of Uses (the
  “Freeware”)."
- Section 16(c): "Freeware is provided to Customer solely for Customer’s own testing and evaluation
  purposes (an “Evaluation”)". The licence runs until "the expiration of the Freeware Term", which
  16(b) defines as "the term identified on Apilayer’s website". **No term is shown** on the
  aviationstack pages read.
- Section 16(d): "all results of testing of the Freeware, whether performed by Customer or another
  third party, are confidential. In no event will Customer publish or disclose the results of any
  testing". This is why no real response may be committed to this public repository (decision 15).
- Section 5(f), on data: "Apilayer is not responsible for the availability of, content of, or
  accuracy of Licensed Data." Section 16(e) caps liability for Freeware at "ONE HUNDRED DOLLARS".
- Section 17(d): "THIS AGREEMENT WILL BE GOVERNED BY AND INTERPRETED IN ACCORDANCE WITH THE LAWS OF
  TEXAS".
- Section 13: Apilayer "reserves the right to gather data on usage of the SaaS Service by Customer,
  including server IP addresses".

Whether this agreement governs a direct aviationstack sign-up is **not stated** on the pages read.
aviationstack.com's "Terms" link redirects to Idera's general website terms
(<https://www.ideracorp.com/Legal/Terms-of-Use>, "Updated: November 1, 2019"), which cover the
website, not the API. The APILayer **Marketplace Terms of Use**
(<https://www.ideracorp.com/Legal/APILayer/Marketplace-Terms-of-Use>, "Effective on May 31, 2022")
cover purchases through the APILayer Marketplace and defer to "the APILayer terms that govern said
API". **No page defines "non-commercial" or "personal use".** Question 1 exists because of this gap.

### Caching, storage, display and attribution

- **Caching and storage:** no clause allows or forbids keeping API responses on any page read.
  The FAQ describes the pattern this ADR uses: caching the first flight data "and then checking for
  changes (e.g., to flight status or gate information)".
- **Attribution and display:** **none required** on any page read.
- On ending: section 10 says that on termination the customer must "purge any Licensed Software".
  Licensed Data is not named. Detour deletes its snapshots anyway (decision 7).

### Privacy

- Idera's privacy notice (<https://www.ideracorp.com/Legal/PrivacyPolicy>; the APILayer
  "PrivacyStatement" link shows the same notice), "Modified and Effective on October 5, 2026": "we
  process such Personal Data in the role of a mere processor on behalf of a customer". It stores
  customer data "in the United States" and transfers it under "the European Commission approved
  standard contractual clauses". **It does not mention API request data.**
- APILayer Data Processing Terms
  (<https://www.ideracorp.com/legal/apilayer/apilayer-data-processing-terms>, no date shown):
  "Active monitoring of api service health, request activity, threat identification, errors,
  performance by Sentry IO SDK." So aviationstack sees each request, from Render's address, with
  the flight code in it. Detour sends nothing else (decision 13).

### The API (documentation read 2026-12-09)

From <https://docs.apilayer.com/aviationstack/docs/getting-started>,
<https://docs.apilayer.com/aviationstack/docs/api-documentation> and the OpenAPI definition 1.0.1
(URL under "Sources"):

- Base URL `https://api.aviationstack.com/v1/`. Authentication: "attach the `access_key` parameter
  to any valid API endpoint URL". "Each Aviationstack account can only be assigned one API access
  key." HTTPS: "You don't need a paid plan to access the `HTTPS` protocol anymore."
- Endpoints by plan (the overview's table): `/v1/flights` "Real-time or historical flights", **All
  Plans**; `/v1/flights?flight_date=` "Historical flights data", **Basic and above**;
  `/v1/flight_schedules`, `/v1/flightsFuture`, `/v1/routes`: **Basic and above**.
- `GET /v1/flights` parameters (OpenAPI): `access_key`, `callback`, `limit`, `offset`,
  `flight_status`, `flight_date`, `dep_iata`, `arr_iata`, `dep_icao`, `arr_icao`, `airline_name`,
  `airline_iata`, `airline_icao`, `flight_number`, `flight_iata`, `flight_icao`, `min_delay_dep`,
  `min_delay_arr`, `max_delay_dep`, `max_delay_arr`, `arr_scheduled_time_arr`,
  `dep_scheduled_time_dep`. `limit`: "Maximum allowed value is 100 below Professional Plan". **No
  per-plan list of parameters** beyond the `flight_date` row above.
- `flight_status`: "Available values: scheduled, active, landed, cancelled, incident, diverted".
- A flight record: `flight_date`, `flight_status`; `departure` and `arrival` each with `airport`,
  `timezone`, `iata`, `icao`, `terminal`, `gate`, `delay` (integer), `scheduled`, `estimated`,
  `actual`, `estimated_runway`, `actual_runway`, `baggage`; `airline` (`name`, `iata`, `icao`);
  `flight` (`number`, `iata`, `icao`, `codeshared`, which may be null); `aircraft`; `live`.
  Terminal, gate and baggage: "Limited to 4 characters by the upstream flight data provider; a
  longer value is returned shortened."
- Freshness: "updated within **30–60 seconds** from the source" (overview).
- Rate limits: a number is given **only** for `/timetable` and `/flightsFuture`: "1 request every 60
  seconds for Free Plans". For `/v1/flights`, only the error `rate_limit_reached` is documented. The
  error list also has `daily_usage_limit_reached` and `fair_use_limit_reached`, **with no figures**.
- Errors: `{"error": {"code", "message", "context"?}}`, the HTTP status as listed in
  `services/api/tests/fixtures/aviationstack/errors-documented.json`.
- **Not documented:** how far ahead `/v1/flights` returns a flight (today only? tomorrow?), whether
  `scheduled`, `estimated` and `actual` are UTC or local clock times (the only example cannot tell,
  see the fixtures' README), what an empty result looks like, and whether `flight_date` for today or
  tomorrow is allowed on Free.

## Decision

### 1. Role and interface

1. aviationstack is used **for status only**: to read a flight's status, terminals, gates, baggage
   belt, delays and estimated and actual times, for flights the user has already entered (ADR 035).
   It is never used to search, to look up a schedule, to fill in the user's fields or inside plan
   generation.
2. **One adapter, one small interface**, so another provider can replace it under a new ADR:
   `FlightStatusProvider.status(carrier, number, local_date, from_airport | None) -> FlightSnapshot
   | NotYetAvailable`, raising `ProviderUnavailable` on any failure. It lives in
   `adapters/aviationstack.py`, built like `photon.py` and `wikimedia.py`.

### 2. The request

3. `GET https://api.aviationstack.com/v1/flights?access_key=…&flight_iata=TP1234`, adding
   `&dep_iata=LIS` when the leg has a From airport. `flight_date` is **not** sent: the overview lists
   it as a Basic feature, and nothing says the Free plan accepts it for today or tomorrow. If the
   Basic plan is chosen later (decision 19), `flight_date` is added and the parser stays the same.
4. **Choosing the record.** Keep the records whose `flight.iata` equals the code, or whose
   `flight.codeshared.flight_iata` equals it. Among them keep those whose `flight_date` equals the
   leg's local departure date and, when known, whose `departure.iata` equals the From airport. If
   one is left, that is the flight. If several are left, take the one with `codeshared` null, then
   the first by `flight.iata`. This rule is deterministic. If none is left, the result is
   `NotYetAvailable`, stored with its time, and it counts as a call.

### 3. What is kept

5. **The snapshot** (`FlightSnapshot`), parsed strictly: `status`; for departure and arrival,
   `terminal`, `gate`, `delay_minutes`, and the `scheduled`, `estimated` and `actual` strings as
   received; `baggage` (arrival); the provider's `timezone` for each airport; the time basis
   (decision 9); `fetched_at`. **Anything missing stays null** and is shown as "not known yet". Only
   these fields are stored. The raw response, `live`, `aircraft` and `airline` are dropped.
6. **Status words** (fixed templates): `scheduled` "Scheduled", `active` "Departed", `landed`
   "Landed", `cancelled` "Cancelled", `diverted` "Diverted", `incident` "The provider reports an
   incident: check with your airline". Any other value is "Status unknown". The words never claim
   more than the provider gave.

### 4. Budget and politeness

7. **Cache table** `app.flight_status`, keyed by (carrier, number, local departure date): the
   snapshot, `fetched_at`, `next_check_at`, `source = 'aviationstack'`, and a note on the source's
   terms. It is user-facing provider data, so it goes in `app`, with **no foreign key into `geo`**.
   **One row per flight, however many trips or people hold it**, so the partner's copy of the same
   flight costs nothing. **Retention:** a row is deleted 7 days after the flight's scheduled
   arrival, or as soon as no leg refers to it. All rows are deleted if aviationstack stops being
   used.
8. **The cap** (question 3). A call is reserved in `app.provider_usage` *before* it is made, as for
   every provider (`adapters/budget.py`). A new check, `reserve_call_window`, sums the last 31 days
   (UTC) and refuses when the poller's share has reached **95**. "Refresh now" may use the last **5**,
   so the total in any 31 days is at most **100**. Errors are counted although aviationstack says
   they do not count: it is safer. A **daily ceiling of 20** stops a runaway bug.
   **The schedule** for one flight (`next_check_at`, used by ADR 037's poller), with times taken
   from the leg's `departure_at`, then from the provider's estimates once known:

   | When | Why |
   |---|---|
   | 3 h before departure | The flight exists, terminal, first delay or cancellation |
   | 90 min before | Gate (often assigned around now) |
   | 40 min before | Gate change, delay |
   | 10 min before | Last gate change, boarding delay |
   | 20 min after the estimated departure | Departed, or still delayed |
   | 15 min after the estimated arrival | Landed, arrival gate and belt |

   That is six calls for a flight: about 15 flights in any 31 days. A 26 h check is added only after
   real responses show that the Free plan returns next-day flights. If a check finds the flight
   cancelled or landed, the remaining checks are dropped. When the cap is reached, the app says
   "Flight updates paused until <date>: monthly limit reached", the date being when the 31-day sum
   falls below the cap again. The check-in reminder (ADR 035) does not depend on the cap.
9. **Politeness:** at most **one call in flight** at a time and at least **60 s between calls**
   (the documented Free figure for `/timetable`; none is given for `/v1/flights`). One attempt per
   check: a retry would spend the budget.

### 5. Errors and fallback

10. **Errors**, by the provider's error code:
    - `usage_limit_reached`, `daily_usage_limit_reached`, `fair_use_limit_reached`: no more calls
      for 24 h, and the cap is treated as reached.
    - `rate_limit_reached` and the upstream 429: wait for `Retry-After`, or 5 minutes.
    - `invalid_access_key`, `missing_access_key`, `inactive_user`, `account_on_hold`,
      `function_access_restricted`, `https_access_restricted`, `api_access_blocked`: stop until the
      API restarts or its settings change, and log the code at error level.
    - 5xx, `maintenance_mode`, timeouts and bad JSON: the shared circuit breaker
      (`adapters/ratelimit.py`).

    Only the HTTP status and the error code are logged, never the message or the URL.
11. **Fallback:** the **last known value, labelled** "as of 14:32 · aviationstack". Once a value
    is older than its next scheduled check by more than 30 minutes, it reads "last known 14:32". A
    flight never fetched reads "Status not known yet". A provider that is down is named, as in Phase
    9 ("Flight status is not available right now"). Reading a trip **never waits** on the provider.

### 6. Times without guessing

12. **Time basis.** The documentation does not say whether `scheduled`, `estimated` and `actual`
    are UTC or local clock times labelled `+00:00`. Each snapshot is checked against the user's own
    departure (ADR 035: start time and `departure_tz`):
    - if the clock digits of `departure.scheduled` equal the user's local departure time, the basis
      is `local`;
    - if the instant equals the user's departure converted to UTC, the basis is `utc`;
    - otherwise, or without the user's time and zone, the basis is `unknown`.

    With `unknown`, the app shows the status, terminals, gates and **delay in minutes** (which needs
    no basis), and **no provider clock times**. Nothing is converted on a guess (hard constraint 5).
    The owner's check on a phone (plan step 8) records which basis real responses have, and this
    ADR is amended with the answer.

### 7. Key, User-Agent, timeout, logs

13. **What leaves the server:** the flight code and, when known, the departure airport code. Never
    a name, a booking reference or a trip. Requests come from Render's server, never from the app
    (architecture rule: the app calls only Detour and the tile host).
14. **Key handling.** `DETOUR_AVIATIONSTACK_KEY` (`SecretStr`), set in **Render's settings only**.
    `.env.example` lists the name with no value. Without a key, the feature is off and the app says
    "Flight status is not set up". The key travels in the query string, so:
    - `logging.py` redacts `access_key=<value>` from every logged string and from exception text,
      with a test;
    - the `httpx` and `httpcore` loggers stay silenced (`security.md` 2.7);
    - the base URL must be `https://` (settings refuse `http://`).

    If the key leaks: create a new one in the aviationstack dashboard and replace it in Render. The
    pages read do not say how a key is reset, so step 3 must find out and write it in
    `docs/deployment.md`.
15. **User-Agent** `DETOUR_AVIATIONSTACK_USER_AGENT`, default
    `Detour-backend/0.1 (+https://github.com/sandiaes/Detour)`, as for the other adapters.
    **Timeout** 8 s (`DETOUR_AVIATIONSTACK_TIMEOUT_SECONDS`).
16. **Never from tests, CI or the app.** Tests use `services/api/tests/fixtures/aviationstack/`:
    documentation examples, and variants built from them and labelled as such. **No real response
    is ever committed** (public repository; SaaS agreement section 16(d)).

### 8. Attribution

17. No attribution is required by the pages read. Detour names the source anyway, because every
    value must say where it came from (hard constraint 5): "aviationstack · updated 14:32" under the
    status, and aviationstack in the credits under More.

### 9. Exit plan

18. In order:
    1. **Basic plan** ($49.99 a month, an amendment to ADR 005). It needs no code change beyond the
       budget figures and `flight_date`. It allows `flightsFuture`, so a flight could be checked
       when it is added weeks ahead (a new decision).
    2. **AeroDataBox** behind the same interface (decision 2), under a new ADR that reads its terms.
       **Not verified here.**
    3. **Off**: flights, reminders and alerts on the user's own data keep working; status disappears.

### 10. The Free plan: the owner's reading, and its risk

19. **Owner decision 1.** The pricing page labels the Free plan "Personal use" and "Non-Commercial
    Use", and Detour fits those words: two people, no revenue, no store. The APILayer SaaS agreement
    section 16 describes free use as "testing and evaluation", for a "Freeware Term identified on
    Apilayer’s website", and no such term is shown. The owner accepts that difference. What follows
    from it:
    - **The cap stays hard.** The budget (decision 8) never lets a 31-day window pass 100 calls.
    - **If apilayer refuses, limits or ends the Free plan for Detour** (an `api_access_blocked`,
      `inactive_user` or `account_on_hold` error, or an e-mail), status stops as decision 10 says, and
      the owner chooses between the Basic plan and turning status off (decision 18). Flights,
      reminders and the rest of the app keep working.
    - **If Detour ever serves people other than the owner and their partner**, or earns money, this
      reading no longer holds: the Basic plan or another provider is needed first.

## Alternatives

| Alternative | Why not (now) |
|---|---|
| FlightStats (Cirium), OAG | Enterprise providers with trials only (brief, section 1). A free trial is not a free tier. |
| FlightAware AeroAPI, AeroDataBox | Not compared on their official pages in this ADR. AeroDataBox stays the named exit (decision 18). |
| ADS-B data sources (live positions) | No gates, terminals or airline delays: the features asked for. |
| Query with `flight_date` on Free | Documented as a Basic feature for historical flights; for today on Free, unknown. Not worth a refused call. |
| Call aviationstack from the app | Puts the key in the APK (`security.md` 2.1) and breaks the architecture rule. |
| A calendar-month cap of 95 | If aviationstack's month starts on another day, two of our months could put up to 190 calls in one of theirs. |
| Keep the raw responses | More licensed data stored than needed; the snapshot fields are enough. |

## Consequences

- Detour gets a first paid-tier-shaped provider. On Free it is limited to about 15 flights in any
  31 days. Its Free-plan use rests on the owner's reading of "Personal use" (decision 19).
- The budget counter learns a rolling window. Logs learn to redact `access_key=`.
- A new user-facing table in `app` with a short retention. It is included in the encrypted daily
  backup (`docs/backups.md`).
- Status is best-effort. Gates and estimates depend on the airport and airline; a missing value
  reads "not known yet", and an unknown time basis shows delays only.
- The open points are named, so a later session can close them: the Free plan's permitted use,
  the time basis, how far ahead `/v1/flights` reaches and the billing month. (Key reset was closed
  in step 3: the dashboard generates a new key; `docs/deployment.md`.)

## Step 3 as built (2026-12-10)

Built, **tests only**: the adapter, the rolling budget, the cache table and the redaction of
`access_key=`. **No request was ever made to aviationstack**: the parser is tested against the
documentation's example and variants built from it by hand (`tests/fixtures/aviationstack/`, each
labelled "VARIANT, NOT A RECORDING"), and the client against a `MockTransport`. Everything that only
a real response can settle stays open (the time basis, an empty result's shape, how far ahead the
Free plan reaches, what a cancelled or gate-less record really looks like). Nothing calls the
adapter yet: the endpoint is step 4 and the poller step 5. Choices the build made where this ADR
left a detail open (the owner may change any):

1. **The interface of decision 2** is `AviationstackClient.flight_status(carrier, number, day, *,
   from_airport, departure_time, departure_tz, refresh) -> FlightStatus | None`. `None` is the ADR's
   `NotYetAvailable` (the answer held no record for that flight, date and airport; it still counted
   as a call). `ProviderUnavailable` carries a short `reason` (`disabled`, `busy`, `paced`, `paused`,
   `quota`, `stopped`, `database`, `rate_limited`, `timeout`, `network`, `http_error`,
   `bad_response`), the provider's well-formed error `code` and a `retry_after`; its subclass
   `FlightBudgetExhausted` (`budget`) means no call was made. The time basis (decision 12) is worked
   out inside the parser when the caller passes the leg's own `departure_time` and `departure_tz`,
   else it is `unknown`.
2. **The snapshot** (`FlightStatus`, strict and frozen) has exactly decision 5's fields: `status`
   (the six words, or `unknown`), `departure` and `arrival` (terminal, gate, `delay_minutes`,
   `scheduled`, `estimated`, `actual` as received, the provider's `timezone`; the arrival also has
   `baggage`), `time_basis`, `fetched_at`, `source`. A terminal, gate or belt longer than 12
   characters, a delay that is not a whole number (or is beyond 7 days), a time that is not ISO
   8601 and a zone that is not an IANA name each become `None`: the parser refuses to guess.
3. **Choosing the record** follows decision 4, with two further tie-breakers after "the one with
   `codeshared` null, then the first by `flight.iata`": the departure airport, then the scheduled
   time. Without them, the same flight leaving two airports and no From airport to tell them apart
   would have been chosen by the order of the provider's list.
4. **Settings** (all `DETOUR_AVIATIONSTACK_*`, names only in `.env.example`): `KEY` (`SecretStr`),
   `ENABLED`, `BASE_URL` (must be `https://`), `USER_AGENT`, `TIMEOUT_SECONDS` (8),
   `MIN_INTERVAL_SECONDS` (60), `MONTHLY_BUDGET` (95, the poller's share), `REFRESH_RESERVE` (5) and
   `DAILY_BUDGET` (20). The adapter is off without a key, with `ENABLED=false`, and in tests unless a
   transport is injected.
5. **Budget.** `reserve_call_window` (`adapters/budget.py`) sums the last 31 UTC days (today
   included) under one advisory lock per provider, so two callers never take the last call, and
   refuses at the cap or at the day's ceiling; it is reserved before the call, as `reserve_call`.
   The poller's calls pass 95 and "Refresh now" passes 100. `window_resume_date` gives the day the
   window slides below the cap, for step 4's "Flight updates paused until <date>". A call the
   politeness rules refuse (too soon, breaker open, one already in flight) is refused **before** the
   budget is touched, so it costs nothing.
6. **Errors** follow decision 10. The quota block (24 h) and the credential stop (until restart) are
   kept in the process, so a Render restart clears them: the next call then returns the same error
   (which is also counted, as decision 8 says) and blocks again. The 60 s pacing is in the process
   too.
7. **Logs.** The adapter logs only the reason, the HTTP status and a well-formed error code (one
   documented error body has a route in its `code`; such a code is dropped). A failure is raised
   after the `except` block that caught the transport error, because inside it the error stays
   attached as `__context__` and its text can carry the request URL, key included: a test found
   exactly that. `logging.py` also redacts `access_key=<value>` (plain or percent-encoded) in any
   text and any field called `access_key`, as a second line.
8. **Cache** (migration `0030`, `app.flight_status`, `flights/status_cache.py`): as decision 7, with
   `result` (`found` or `not_yet_available`), the snapshot as jsonb, `fetched_at`, `next_check_at`,
   `retain_until`, and `source` and `source_note` in every row. `retain_until` is 7 days after the
   leg's arrival instant, else the provider's scheduled arrival, else the end of the day after the
   departure date. `purge_expired` deletes by it; nothing calls it yet (the poller will, step 5). The
   "or as soon as no leg refers to it" part of decision 7 needs the poller and is not built.
9. **Key reset** (the open point of decision 14): the getting-started page says "You can always
   generate a new key using your account dashboard" (read 2026-12-10); written in
   `docs/deployment.md`. It does not say the old key stops working at once.

## Step 4 as built (2026-12-10)

Built, **tests only**: `GET /v1/trips/{id}/flights/{item_id}/status`, `POST .../status/refresh`, the
status row under a flight in the app, the generated client. **No call was ever made to
aviationstack**, nothing was checked on a device and there is no migration (the cache is step 3's
`app.flight_status`). Choices the build made where the plan's text or this ADR left a detail open
(the owner may change any):

1. **The read** returns `FlightStatusView`: `state` (`found`, `not_yet_available`, `not_fetched`), the
   `snapshot` of decision 5 exactly as the adapter parsed it, `fetched_at` (also set when the
   provider had nothing), `source`, `stale` (decision 11: more than 30 minutes past `next_check_at`;
   until the poller of step 5 sets that column it is always false), `refreshable`,
   `budget_exhausted_until` and `provider_problem`. It makes two database reads (the cache and the
   budget counter) and **no provider call, whatever the cache holds**; a test counts the requests.
   Authorised like every trip read (membership; 404 for anyone else and for an item that is not a
   flight of that trip; 422 `flight_incomplete` without a carrier, number or a dated day).
2. **`refreshable`** is true when all of these hold, and the same function refuses the POST: the leg
   has a departure instant (start time and departure zone; else the POST says `no_departure`), the
   time is **within 6 hours before or after the departure** (the plan says "within 6 h of
   departure"; read as either side, so the arrival of a short flight can be refreshed; a long-haul
   arrival cannot, and a later change would only move `REFRESH_WINDOW`), the cached answer is **older
   than 15 minutes** (exactly 15 is fresh), the budget allows one more call and `provider_problem`
   is null.
3. **The refresh** takes a transaction-scoped advisory lock keyed by flight and local date (12 s
   `lock_timeout`; a phone that cannot get it in time is told `busy`), then **re-reads the cache**: if
   the first phone's answer is under 15 minutes old, it is returned with no call. That is how two
   phones cause one call; a test with two threads and a 0.6 s provider proves it and fails without
   the lock. The lock holds one idle connection and nothing else, and the call and the cache write use
   their own connections. The call is `flight_status(..., refresh=True)`, so it may spend the five
   calls the poller leaves. The cache keeps the row's `next_check_at` (step 5 owns the schedule) and
   sets `retain_until` to 7 days after the leg's own arrival instant.
4. **The budget on read.** `budget_exhausted_until` is `window_resume_date(cap 100, daily 20)`: the
   first UTC day a **refresh** may be made again. It reads the counter without reserving anything. A
   spent day (20 calls) reads "until tomorrow". At 95 calls the poller's share is gone but a refresh
   still has five, and the read says nothing is paused. The app writes the ADR's words: "Flight
   updates paused until Sun 3 Jan: monthly limit reached" (also true of a spent day, which no real
   use should reach).
5. **Errors.** POST: 409 `refresh_not_allowed` (`reason`: `too_early`, `too_late`, `no_departure`),
   409 `flight_budget_exhausted` (with `budget_exhausted_until`), 503 `flight_status_unavailable` with
   the adapter's reason (`not_set_up`, `busy`, `paced`, `paused`, `quota`, `stopped`, `database`,
   `rate_limited`, `timeout`, `network`, `http_error`, `bad_response`) and `retry_after_seconds` when
   the provider or the pacing gave one. The provider's own code, message and URL never reach the body.
   A failed refresh leaves the cache as it was.
6. **`provider_problem`** is what the API process already knows without calling
   (`AviationstackClient.problem()`): `not_set_up` (no key or switched off), `stopped` (decision 10's
   credential codes), `quota` (24 h block), `paused` (the circuit breaker is open). It is in the
   process's memory, so a Render restart forgets it and the next refresh finds out again at the cost
   of one counted call (known limitation).
7. **The app.** Under a flight in the day list (the itinerary screen and the Map tab of a trip; not a
   past trip, not a change preview, not a flight without its airline code, number or a dated day):
   a chip with the status word (decision 6; `incident` reads "Incident" with the sentence of decision
   6 below it), a second chip "+35 min" when the delay is positive, "Terminal 2 · Gate D11", the delay
   line when it is zero ("On time"), early or not known, the arrival terminal, gate and belt **only
   when known**, "updated 14:32 · aviationstack" (or "last known 14:32", or "aviationstack has no
   record of this flight yet · checked 14:32"), and Refresh while `refreshable`. **Every value the
   provider left out reads "not known yet".** The time is the phone's own clock: the server's instant,
   shown by the phone, no zone arithmetic. **The provider's scheduled, estimated and actual times are
   not shown**: decision 12's time basis is still unsettled, and the delay in minutes needs none. A
   saved copy that was not read in this session (offline) shows no Refresh. A provider that is down,
   a spent budget and a failed refresh are each written beside the last status, naming aviationstack.
8. **Credit.** `GET /v1/attributions` adds "Flight status from aviationstack" (More, Settings, Credits)
   while the provider is switched on, as decision 17 says; with no key it is not listed.
9. **Not built:** the poller, push and a row's deletion (`purge_expired` exists and nothing calls it,
   so a cached row stays until step 5), the Home airport setting, and anything that needs a real
   answer (the time basis, how far ahead the Free plan reaches, what a cancelled or gate-less record
   really looks like).

## Step 5 (2026-12-10): what changed here

The poller of ADR 037 is built ("Step 5 as built" there). For this ADR: the schedule of decision 8
is in `flights/schedule.py`; `next_check_at` is now set by every answer, the poller's and a
refresh's, so `stale` (decision 11) is live and a refresh satisfies the checks it overtakes (step
4's item 3 said a refresh kept the row's `next_check_at`); a flight costs at most six scheduled
calls; a failed scheduled call is one attempt (decision 9), noted in migration `0031`'s `polls`,
`last_attempt_at` and `result = 'pending'`; and the retention of decision 7 is enforced on every
run, including "as soon as no leg refers to it".

## Step 7 review (2026-12-11): what changed here

The security and privacy review of steps 3 to 6 is recorded in ADR 037, "Step 7 review". For this
ADR: the calls are kept to the trips of the people in `DETOUR_FLIGHT_STATUS_PERSON_IDS` when it is
set (anyone else's flight reads "not set up", so a stranger who registers cannot spend the 100 calls
or steer a flight the owner holds), and "Refresh now" has a limit of its own in `abuse.py`, 6 an
hour per phone. Decision 8's split of the budget is unchanged.

## Sources (read 2026-12-09)

| Page | Read |
|---|---|
| <https://aviationstack.com/pricing> and <https://aviationstack.com/product> | ✅ |
| <https://aviationstack.com/faq> | ✅ |
| <https://aviationstack.com/billing-overages-documentation> | ✅ |
| <https://docs.apilayer.com/aviationstack/docs/api-documentation>, `getting-started`, `quickstart-guide`, `api-features` | ✅ |
| OpenAPI definition 1.0.1: <https://docs.apilayer.com/services/api/published-definition?productId=46bcc147-0d0c-48f4-9804-a2ab9c60c5f0&tocId=ec111ddf-d017-46ca-b5f4-a35cddc85b61&flattened=false&format=json&filename=API+Endpoints> | ✅ downloaded and read |
| APILayer Master SaaS Subscription Agreement (PDF, version 082523ns), linked from <https://www.ideracorp.com/legal/APILayer> | ✅ text extracted from the PDF |
| <https://www.ideracorp.com/Legal/APILayer/Marketplace-Terms-of-Use> | ✅ |
| <https://www.ideracorp.com/legal/apilayer/apilayer-data-processing-terms>, `/Legal/APILayer/Subprocessors` | ✅ |
| <https://www.ideracorp.com/Legal/PrivacyPolicy>, `/Legal/APILayer/PrivacyStatement` | ◐ the end of each page was read through a summary |
| <https://www.ideracorp.com/Legal/Terms-of-Use> (where aviationstack.com/terms leads) | ✅ |
| <https://apilayer.com/terms>, <https://apilayer.com/privacy> | 404 (after the owner allowed the host); <https://apilayer.com/> links to the Idera pages above |
| <https://docs.apilayer.com/aviationstack/docs/aviationstack-api-v-1-0-0> | ✗ 404 (the OpenAPI definition above replaces it) |
