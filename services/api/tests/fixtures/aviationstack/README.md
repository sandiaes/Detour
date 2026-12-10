# aviationstack fixtures

**No file here is a live recording.** The owner chose on 2026-12-09 to skip the hand-made calls of
step 0 (`docs/briefs/plan-flight-status-aviationstack.md`) and to rely on the published
documentation instead. No request was made to aviationstack from this repository, from CI or from
a development session.

| File | What it is |
|---|---|
| `flights-documented.json` | The example response of `GET /v1/flights`, copied unchanged from `components.schemas.Flights.example` in the aviationstack OpenAPI definition 1.0.1 |
| `errors-documented.json` | Every error body in `components.responses` of the same definition, keyed by HTTP status and error code |
| `flights-scheduled-variant.json` | Variant (step 3, 2026-12-10): the documented record as a flight not yet departed |
| `flights-landed-variant.json` | Variant: the same flight landed, with an arrival delay, actual time and belt |
| `flights-cancelled-variant.json` | Variant: cancelled, no estimate, gate or belt |
| `flights-missing-gate-variant.json` | Variant: scheduled, no terminal, gate, estimate, delay or belt (null or absent) |
| `flights-empty-variant.json` | Variant: `data` is an empty list (a flight the feed does not have yet) |
| `flights-several-variant.json` | Variant: seven records, to test which one is the flight: other dates, another departure airport, a codeshare, another flight number, a duplicate |

Source, read 2026-12-09:
<https://docs.apilayer.com/services/api/published-definition?productId=46bcc147-0d0c-48f4-9804-a2ab9c60c5f0&tocId=ec111ddf-d017-46ca-b5f4-a35cddc85b61&flattened=false&format=json&filename=API+Endpoints>
(linked from <https://docs.apilayer.com/aviationstack/docs/aviationstack-v-1-0-1.md>).

Each file has a `_note` field saying where it came from; a parser must ignore it.

## What these examples do not settle

- **Time basis.** The example gives departure (SFO) and arrival (DFW) both scheduled at
  `2019-12-12T04:20:00+00:00`. That cannot be a real flight under any reading, so it does not say
  whether the times are UTC or local clock times labelled `+00:00`. ADR 036, decision 9 handles
  this without guessing.
- **Missing values.** The documentation does not show a flight without a gate, an estimate or a
  `live` block, or a cancelled or diverted flight. Step 3 added variants built from
  `flights-documented.json` (the `*-variant.json` files above). Each starts its `_note` with
  "VARIANT, NOT A RECORDING", says what was changed, and was written by hand: how a real cancelled
  or gate-less record looks is still unknown, and the parser's tests only show it reads what the
  documentation describes (and survives what it does not). A `diverted` or `incident` status is
  tested by changing the status word of the documented record in the test itself.
- **An empty result** (a flight the real-time feed does not have yet) is not documented.
  `flights-empty-variant.json` assumes `data: []`, which is what the API's pagination block
  (`count`, `total`) suggests.

## Rules (ADR 036)

- **Never commit a real response.** The repository is public (ADR 007 addendum). The APILayer
  Master SaaS Subscription Agreement, section 16(d), treats "all results of testing of the
  Freeware" as confidential, and no page read allows redistributing the data. Real responses stay in
  the production database, under the retention of ADR 036.
- No test, CI job or app build calls aviationstack. Tests load these files.
