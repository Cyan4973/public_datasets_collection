# Seattle SDOT 2024 paid parking: per-blockface minute occupancy (uint8)

`paidoccupancy` from the City of Seattle's *2024 Paid Parking Occupancy* table
(data.seattle.gov view `snbb-v8b9`, Public Domain, SDOT). It is the number of
spaces on one blockface with an active paid session (pay station or PayByPhone)
in each paid minute. One sample is one blockface's full 2024 timeline: every
published row in `occupancydatetime` order, with days concatenated and no padding.
It is stored as raw uint8.

## Source and licence

- Portal page: https://data.seattle.gov/d/snbb-v8b9
- Metadata: https://data.seattle.gov/api/views/snbb-v8b9.json, which has
  `"licenseId": "PUBLIC_DOMAIN"`, `"license": {"name": "Public Domain"}` and
  attribution "Seattle Department of Transportation". `download.sh` re-checks
  these fields.
- Version pin: `rowsUpdatedAt` 1772312435 (2026-02-28). If upstream republishes
  the table, `download.sh` fails with a re-pin message.
- The table has one row per blockface per paid minute: `sourceelementkey`,
  `occupancydatetime` (local floating time, whole minutes), `paidoccupancy`,
  `parkingspacecount`, `parkingcategory`, names, area and location. Paid hours
  vary by blockface, usually 08:00-17:59, 08:00-19:59 or 08:00-21:59 on
  Monday to Saturday. There are no rows on Sundays, on holidays or outside paid
  hours.
- Group query run on 2026-12-20: 1,409 Paid Parking keys, 135 Restricted
  Parking Zone keys and 1 Carpool Parking key, with no key in two categories.
  The paid keys hold 276.9M rows. The `cachedContents` count of 223M rows in the
  view metadata is stale.

## Selection

The selection is pinned in `scripts/selected_blockfaces.tsv`.
`scripts/select_blockfaces.py` produced it from the group query in
`discover.sh`. The rule is:

1. keep keys with `parkingcategory = 'Paid Parking'` and at least 150,000 rows
   in 2024, which gives 1,259 near-full-year blockfaces;
2. sort them by integer key and keep every second one.

The result is 630 blockfaces and 131,030,663 rows. Each row of the TSV also
pins the key's row count, sum and maximum of `paidoccupancy`, and its
min/max `parkingspacecount`.

Fixed drop rule: a blockface with fewer than 1,000 nonzero minutes or fewer
than 3 distinct values is dropped and listed in `build_stats.json`. No key is
expected to be dropped: the lowest mean occupancy among the eligible keys is
0.11 and every maximum is at least 3.

## Download

`download.sh` sends one SoQL request per calendar day of 2024, 366 requests,
4 in parallel:

```
/resource/snbb-v8b9.csv?$select=sourceelementkey,occupancydatetime,paidoccupancy
  &$where=occupancydatetime between 'DT00:00:00' and 'DT23:59:59'
          AND parkingcategory='Paid Parking' AND sourceelementkey in (<630 keys>)
  &$order=sourceelementkey,occupancydatetime&$limit=1000000
```

A full-year query for a single blockface takes about 150 s on the server
whether or not it has an `$order` clause, which would mean about 26 h for 630
keys. A day window takes about 30-40 s and returns about 430-460k rows. A
Sunday returns only the header in under 1 s.

Responses are kept gzip-compressed, as the server sends them: about 1.3-1.4 MB
per paid day, roughly 420 MB in total. Each day file is validated before it
is moved into place:

- exact header;
- every key belongs to the pinned set;
- every timestamp is a whole minute of the requested date;
- every value is an integer in 0..255;
- (key, time) increases strictly;
- the row count is below `$limit`, so a truncated response is detected.

After all days are fetched, the row count, `paidoccupancy` sum and maximum of
each blockface must equal the pinned group-query values. Re-runs skip the days
that are already done.

## Build and verify

- `build.sh` (`scripts/build.py`) works on local files only. It processes the
  dates in calendar order and appends each row's value to its blockface. It
  writes:
  - `samples/<id>/paid_occupancy_u8/blockface_<key:06d>.bin`;
  - `index/<id>/samples.jsonl`, with the required fields plus key, first and
    last timestamp, paid days, minute runs, capacity range, min/max, nonzero
    minutes, distinct values and SHA-256;
  - `filtered/<id>/build_stats.json`, with per-day row counts and a value
    histogram;
  - `filtered/<id>/day_runs.jsonl`, with per-blockface runs
    `[date, start_minute, length]` that reconstruct every timestamp. These are
    metadata only, not a series.
- `verify.sh` (`scripts/verify.py`) re-decodes every day file with a separate
  parser (zlib streaming and byte-level splitting, instead of gzip and csv).
  It applies the same policy and drop rule, then requires:
  - byte-identical samples (SHA-256);
  - the pinned totals;
  - an index matching the files, with no stray files;
  - manifest `sample_count` and `total_size_bytes` equal to the realized
    output;
  - no constant or duplicate samples, and the floors and the cap met.

## Character of the data, and caveats

- Values are small integers. The 2024 column range is 0..96, and the selected
  keys reach maxima of 3..96. Occupancy steps by ±1 when a session starts or
  expires, with long plateaus and a daily cycle. On four probe blockfaces the
  value changes in 2-8% of minutes and is zero in 7-43% of minutes.
- `paidoccupancy` often exceeds `parkingspacecount`: 1,287 of the 1,409 paid
  blockfaces have a 2024 maximum above their space count, because sessions
  stay active after cars leave early. Values are kept as published.
- Capacity ranges from 1 to 54 spaces, so blockfaces differ in level. All
  samples still share the same unit (count of paid sessions), the same integer
  lattice, the same 1-minute cadence and the same SDOT derivation.
- Gaps inside a day exist, for example 75 of 1,341 blockface-days on
  2024-10-02 had non-contiguous minutes. 122 paid keys change
  `parkingspacecount` during the year. Both are kept as published; the gaps
  appear only as run breaks in `day_runs.jsonl`.
- `paidoccupancy` is derived by SDOT from transactions and is not a sensor
  reading. It is the published column, not a local remap.
- Closest existing families: `opendata_bcn_bicing_station_bikes_available_u8`
  (GBFS station counts, about 5-minute cadence) and
  `uci_parking_birmingham_occupancy_i16` (car-park occupancy every 30 min,
  16-bit). A pre-download Strict v2 feature-distance probe on 4 full-year
  blockfaces put Bicing mechanical bikes nearest, at fdist 0.174. The clone
  threshold is below 0.15.
