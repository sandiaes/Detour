# Privacy

What Detour keeps, where, for how long, and how to delete it. Written for the owner, who is also its
only user (ADR 004 addendum: the owner and one other person at most). Last reviewed 2026-11-15
(Phase 9). The threat model is in [`security.md`](security.md); backups in [`backups.md`](backups.md).

## 1. In one paragraph

Detour has no sign-in: no email, password or phone number. The app registers an anonymous
**installation** and keeps its token in the phone's secure storage. Since ADR 034 each installation
belongs to a **person** (you), and other phones join you with a one-time code; a recovery code, if
you made one, brings everything back on a new phone. Trips, plans, your own places and stays are
stored on the backend (Supabase, schema `app`) under your person. **Documents (tickets, bookings, insurance)** are uploaded to the trip
when "Upload to the trip" is on (the default since ADR 034); one you keep on this phone only never
leaves it unless you put it in an export file. The app talks only to the Detour backend and
the map tile host; searches that need an outside service (Photon, Wikidata, Commons, the routing
server) are made by the backend, without your installation or trip.

## 2. What is stored where

| Data | Where | Who can read it | How long |
|---|---|---|---|
| Installation token | Phone, secure storage (Android Keystore) | The app | Until uninstall |
| Your name and the people you linked with (ADR 034, optional) | Backend, `app.person.display_name`, `app.person_link` | The people on your shared trips see your name; a linked person sees that you are linked | Until you clear the name or unlink |
| Your phones (ADR 034): which installations belong to you, when each was added and last used; a keyed hash of your recovery code and of each link code | Backend, `app.person`, `app.installation`, `app.link_code` | The owner of the Supabase project (hashes only: the codes cannot be read back) | Until deleted (see 5) |
| Trips, days, stops, times, your own places, stays, visited marks | Backend database (Supabase Free, EU North), schema `app` | Anyone holding your token; the owner of the Supabase project | Until you delete the trip; your own places until deleted (see 5) |
| A copy of what the app last read (trip list, plans) | Phone, SQLite `detour-cache.db`, table `cache` | The app | Replaced on each read; cleared if the installation changes |
| Documents kept on this phone only: files and their titles, links, dates, notes | Phone, the app's private files and table `trip_document` | The app | Until you delete them or the trip, or uninstall |
| Check-in reminders (ADR 035, step 2): your choice for each flight (hours before departure, or off), and the notifications scheduled from it (time and text) | Phone only: SQLite table `flight_reminder`, and Android's own list of scheduled notifications. **Never sent to the backend, never shared with a trip's members, never in a `.detour` file** | The app and Android | Until you change it, remove the flight or the trip, or uninstall |
| Flight status (ADR 036, step 4): what aviationstack last said about a flight (status, terminals, gates, delay, baggage belt), when it was asked, **no raw response** | Backend, `app.flight_status`, one row per flight however many trips or people hold it; a copy on each phone that opened it, in the read cache | Everyone on a trip that holds the flight, through the API only (with `DETOUR_FLIGHT_STATUS_PERSON_IDS` set, only on the listed people's trips: anyone else's copy of the flight reads as not set up); the owner of the Supabase project | Seven days after the flight's scheduled arrival, or as soon as no trip holds the flight (the poller deletes it), the phone's copy until replaced |
| Flight events (ADR 037, step 5): what changed in a flight (gate assigned or changed, delay, cancelled, diverted, departed, landed), when it was seen, and whether it is an alert. No person, trip or device | Backend, `app.flight_event`, with its flight's row | Nobody through the API; the owner of the Supabase project | With its flight's row |
| Flight alerts (ADR 037, step 6): **only after you turn "Flight alerts on this phone" on**, this phone's Firebase address (the push token) for the phone, which of a flight's people are on it (`travellers`, person ids, in the flight's data), and a record that an alert was sent to a phone (event, phone, result, time). Switching it off deletes the token | Backend, `app.device_push_token`, `app.flight_alert_delivery`; the token also with Google (Firebase) for as long as the phone is registered there. Each alert sends **Google** the token and the alert's text (the flight number, the leg's *To* name, the gate or the delay, and for a delay the leg's *From* name with the new departure time) and, to open the right place on a tap, the trip's id, the day, the leg's id and the template's code; Google also learns the phone's Firebase installation id and IP address when the app registers | The owner of the Supabase project; Google (Firebase Cloud Messaging) as the delivery service. Not the other people on the trip: they see who is on a flight, never a token | The token until you switch alerts off, remove the phone, sign it out, FCM says it is invalid, or the device is deleted; delivery records with their event (the flight's row). The phone is registered with Firebase only after you turn the switch on; Firebase keeps its installation id until the app is uninstalled or its data cleared |
| Documents uploaded to a trip (ADR 034, step 6) | Backend: the file **as you picked it** (a photo keeps its own metadata) in the private `trip-files` bucket, its description in `app.trip_document`; a copy on each phone that opened or pre-downloaded it | Everyone on the trip, through the API only; the owner of the Supabase project (stored encrypted at rest by Supabase, not end-to-end) | Until deleted (for everyone), kept on one phone only, or the trip is deleted |
| Links to your photo albums | Backend, `app.trip_album` (ADR 034, step 5), with a copy on each phone (`trip_extra`) | Everyone on the trip; the owner of the Supabase project. The album itself stays in Google Photos under its own sharing | Until removed, or the trip is deleted |
| A cover picture chosen from a phone | Backend: a JPEG of at most 1600 px **without location or camera data** in the private `trip-files` bucket (`app.trip_file`); a copy in each phone's `covers/` folder | Everyone on the trip, through the API only; the owner of the Supabase project | Until replaced, removed ("Automatic photo") or the trip is deleted |
| Export files (`.detour`) | Wherever you send them (share sheet) | Whoever gets the file | Your choice |
| Request logs | Render (the API host) | The owner of the Render account | Render's log retention |
| Provider usage counters | Backend, `app.provider_usage` | Owner | Kept (a row a provider a day) |
| Daily backup of `app` (when Actions runs) | GitHub Actions artifact | Collaborators of the private repository | 30 days |

**Not collected:** no name, email, phone number, contacts, location, advertising identifier,
analytics or crash reporting. **The APK asks for one permission beyond the internet: notifications**
(Android 13 and later; ADR 035), asked **only when you save a flight with its check-in reminder on**,
after the app says why, never at start. If you refuse, the flight is saved without a reminder and the
app does not ask again until you turn a reminder on. The location, "draw over other apps" and
exact-alarm permissions that libraries declare are removed from the build (Phase 9; ADR 035 decision
12). The reminders are local notifications: no push token is read and nothing is sent to Google or to
the backend for them. (The notifications library carries Firebase Cloud Messaging code for the push
alerts of ADR 037, which are not built; without the project's `google-services.json` it is not set
up. This is to be confirmed on the built APK.)

## 3. Documents stay on this phone (ADR 023)

- They are copied into the app's private storage and are **never uploaded**.
- **Uninstalling the app deletes them**, and so does deleting their trip. Android's automatic cloud
  backup is switched off for Detour (Phase 9), so they are not in a Google backup either.
- The only way to keep them across a reinstall or a new phone is **"Back up all trips" with
  documents** (More) or **Export trip** with documents. The `.detour` file is a plain zip:
  **the documents in it are not encrypted** (ADR 028). Keep the file somewhere private, and delete
  copies you no longer need.

## 4. What outside services see

| Service | Called by | What it receives |
|---|---|---|
| OpenFreeMap (tiles) | The app | Map tile requests for the area on screen, the phone's IP address |
| Photon (search) | The backend | The words you search and a point to bias the search; never your installation or trip |
| FOSSGIS Valhalla (travel times) | The backend | Pairs of coordinates of stops; no names, installation or trip |
| Wikidata, Commons, Wikipedia (names, photos) | The backend | Identifiers of public places and photo files |
| aviationstack (flight status, ADR 036; only when the owner has set its key) | The backend, never the app: the poller inside the API at the checks of ADR 036's schedule (ADR 037), and "Refresh now". Opening a flight's status never calls it. With `DETOUR_FLIGHT_STATUS_PERSON_IDS` set, only for the flights of the listed people's trips | The flight code (`TP1234`) and, if the flight has one, its departure airport code, from Render's address. No name, date, trip or installation. The provider's own privacy notice does not mention API request data (ADR 036) |
| Render, Supabase, GitHub | Host the backend, database, builds and backups | Everything stored there (section 2) |

The backend's requests carry an identifying User-Agent that names the project, as the providers ask.

## 5. Deleting

| To delete | How | What remains |
|---|---|---|
| A trip | Trip menu, Settings, Delete trip (confirmation) | Its documents and their files, its album links and its cover picture are deleted on the phone; on the server its plans, stops, stays and visits go. Your own places used by it stay (they belong to the installation) |
| A document | The document, Delete (confirmation) | Nothing |
| Everything on the phone | Uninstall Detour | The server data stays. Another of your phones still reaches it; so does a new phone with your recovery code (ADR 034). Without either, nothing can reach it any more |
| Another of your phones | More, Your phones, Remove | It is signed out at once and starts again as a new, empty phone; documents kept only on it stay on it |
| Everything on the server | No button. In Supabase's SQL editor, with the "Person" identifier from Settings, run `DELETE FROM app.trip WHERE owner_person_id = '<id>';` then `DELETE FROM app.person WHERE id = '<id>';` (in that order: a stop still using one of your places blocks the second statement). The second removes your phones, codes, places and overrides with it | Backups made before, for up to 30 days |

The "Person" identifier is shown in Settings (it is the id of your first phone). A reinstalled app
is a new, empty phone until you type a code from another phone of yours, or your recovery code,
under More, Your phones (ADR 034); an export file still works as well.

## 6. Licences of cached provider data

Imported and cached data keeps its licence, and the app shows the credits: OpenStreetMap (ODbL),
GeoNames (CC BY 4.0), photos from Wikimedia Commons with author and licence on each photo and in
"Image credits", travel times from the FOSSGIS server (cached in `geo.travel_time`). Export files carry
your own trips and stops as snapshots (name and point), which is your data; they carry no photos.
They do carry the links to your photo albums (ADR 031): anyone with a shared album's link can open
the album, so treat the file like the link.
