# digitraffic_rata_passenger_stop_delay_seconds_i16

Per-stop measured delay of Finnish passenger trains, in signed integer seconds.
The data comes from the Fintraffic Digitraffic rail open-data API. There is one
little-endian int16 sample per operating day, for 2023-01-01..2024-12-31
(724 of 731 days; 7 days without regular passenger service are excluded,
see below).

## Source and license

- API: `https://rata.digitraffic.fi/api/v1/trains/{YYYY-MM-DD}`. It returns
  every train of that departure date with its `timeTableRows`. The bulk
  dump routes for trains (`/api/v1/trains/dumps/...`) returned 404 on
  2026-12-21, so the recipe uses the per-date endpoint, one request per day.
- License: CC BY 4.0, from https://www.digitraffic.fi/en/terms-of-service/:
  "Fintraffic's open data is licensed under the Creative Commons 4.0 By
  license. It gives the right to distribute, remix, tweak, and build upon our
  data, even commercially, as long as you credit the source for the original
  creation." Credit: *Source: Fintraffic / digitraffic.fi, license CC 4.0 BY*.
- Access is anonymous. The recipe sends the provider-requested
  `Digitraffic-User` header and makes about 1 request/s.

## What is emitted

For each day, the recipe keeps trains with `trainCategory` equal to `Commuter`
or `Long-distance`. For every `timeTableRows` entry that has both `actualTime`
and `scheduledTime`, it computes:

    value = actualTime - scheduledTime   (whole seconds; + late, - early)

Order:
- trains by `trainNumber` ascending (a stable sort; the API already returns
  them in this order);
- within a train, rows in API route order (DEPARTURE and ARRIVAL rows
  interleaved as published).

Each sample is therefore the concatenation of that day's stop-by-stop delay
trajectories of all passenger trains. Output path:
`samples/<id>/stop_delay_seconds_i16/YYYY-MM-DD.i16`.

Single primary series. The recipe does not emit cancellation flags, station
codes, train numbers, causes or dwell times.

## Why this is coherent

- One quantity: seconds of delay, measured by one system (Fintraffic traffic
  management actual times, at second resolution), on one network.
- Freight (Cargo), Locomotive, Shunting and On-track-machine categories are
  excluded, because they are a different operating regime with a much wider
  spread.
- Commuter (HSL/VR local trains) and Long-distance (IC, S, P, night trains)
  share one timetable and one recording process.

## Natural record

The natural record is the per-date API response, which holds all trains of one
operating day. The individual train run is a smaller unit: about 20–100 rows
for a commuter run, a few hundred for a long-distance run. That is below the
1,000-value median floor, so the recipe uses the publisher's per-day query
unit. This matches the accepted `rijdendetreinen_nl_train_departure_delay_minutes_u8`,
which takes one publisher monthly file per sample. Realized per day:
30,959–57,512 values (median 48,284) from 670–1,244 passenger trains.

## Excluded days (no regular passenger service)

7 days are days without regular passenger service (near-total cancellation;
≥94% of passenger timetable rows flagged cancelled): 2023-03-20, 2023-03-21,
2023-03-22, 2023-03-23, 2023-12-14, 2024-02-02, 2024-02-12. The raw JSON
shows, per day:
- 1,096–1,127 of 1,121–1,159 passenger trains carry `cancelled: true`;
- 94.6% (2024-02-02) to 99.8% (2023-03-21) of passenger timetable rows are
  flagged `cancelled`;
- only 83–2,967 rows (out of about 54k) carry an `actualTime`, i.e.
  0.2%–5.2% coverage, against 64.6% on the next lowest day and a median of
  96.6%.

The recipe does not assert a cause. The few trains that did run on these days
are not a sample of the regular delay process (2023-03-21 keeps 83 values, all
strongly negative), so a day is excluded when fewer than 50% of its passenger
timetable rows carry an `actualTime`. build and verify each apply this rule
from their own row counts. `filtered/<id>/build_stats.json` lists the excluded
days with `passenger_trains`, `cancelled_trains` (train-level `cancelled`
true) and `cancelled_row_share`, so the data records the rationale. Result:
724 of 731 days.

## Native extremes, kept

The recipe does no outlier filtering. The realized range is -13,040..+32,280 s.
These values are native records: real multi-hour disruptions, or tracking
anomalies as published. Rows flagged `cancelled` that still carry an
`actualTime` are kept too (2,149 rows).

35 rows fall outside int16. They are excluded and counted, and all of them are
on 2024-09-01, from two night trains:
- PYO 265: its last 34 rows, at about +43,000..+44,800 s (about 12 h late);
- PYO 273: one row at +32,860 s. Its other rows, up to +32,280 s, are kept.

## Revisions / pinning

The API is live JSON without an ETag, and past days can be revised slightly.
`download.sh` writes `downloads/<id>/day_manifest.tsv`, with gz bytes,
inflated bytes, the sha256 of the inflated JSON, and train and value counts.
The recipe pins the realized download of 2026-12-21 in `sources.tsv`, a copy
of that run's `day_manifest.tsv` (731 rows plus header; 731 gzip bodies,
569,401,707 bytes in total). On every re-download, `download.sh` compares the
new `day_manifest.tsv` with `sources.tsv` and reports json_sha256 drift as a
WARNING; it never fails on drift. `verify.sh` also reports how many local days
differ from `sources.tsv`, again without failing. Because the API can revise
past days, a rebuild from a later download may not be byte-identical.

## Realized statistics (724 days)

- 34,379,578 values, 68,759,156 bytes, 18,046 distinct values.
- mean +128.3 s, std 497.3 s.
- Exact zero: 0.65% of values. The most common value (+14 s) covers 1.0%.
- Values outside -256..255 (high byte not a sign extension): 10.65%.
- The distribution shifts from day to day. Some days peak at +10..+20 s, and
  winter days have a heavier late tail.
- Strict v2 gate on the full build: verdict OK. Nearest family
  `tr_train:suitesparse_bcsstk18_gap`, fdist 0.332, not a clone. Production
  gap +1.99%: the production model is at parity, so this is a breadth
  addition, not a compression-gap case.
- Not a new modality: the corpus already has a train-service-delay family,
  `rijdendetreinen_nl_train_departure_delay_minutes_u8` (Dutch departure
  delays, u8 minutes). This recipe adds a new source (Finnish network) at
  second resolution and int16 width.

## Scripts

- `download.sh`: fetches the 731 per-day gzip bodies (resumable per day,
  validated per day), then re-validates all days and writes `day_manifest.tsv`.
- `build.sh` runs `scripts/rata_delay.py build`, using local files only.
- `verify.sh` runs `scripts/rata_delay.py verify`. This is an independent
  parse path (`object_pairs_hook`, regex plus `calendar.timegm`, dict grouping by
  `trainNumber`). It checks for byte-identical samples, index fields, floors,
  constant or degenerate output, and manifest scope.
