# BTS On-Time Performance: taxi-out minutes per origin airport-month (2023-2024), uint8

US DOT Bureau of Transportation Statistics (BTS) Reporting Carrier On-Time
Performance (1987-present) table, monthly PREZIP bulk files for 2023-01 through
2024-12. One primary series: `TaxiOut`, the whole minutes between gate departure
(OUT) and wheels-off (OFF) for each reported domestic departure.

## Natural record

One origin airport x one calendar month: every non-cancelled reported
departure with a TaxiOut value, in actual departure-time order, one uint8 per
departure. Only airport-months with at least 1,000 kept departures are emitted
(85-100 airports per month in practice). Files are
`samples/<id>/taxi_out_minutes_u8/YYYY-MM_<ORIGIN>.bin`.

## Realized scope (build of 2026-12-16)

- 2,210 samples, 12,461,712 uint8 values (= bytes), all 24 months, 102
  distinct origins (80 of them present in all 24 months).
- Departures per sample: min 1,000, median 3,376, max 29,697 (2024-05 ATL).
- Values 1..222, 195 distinct values overall. The most common are 13, 12, 14,
  15 and 11 minutes, each 7-8% of all values.
- 30,732 diverted departures kept. TaxiOut > 255 occurred once in the 24
  months (2023-11, at an airport below the 1,000 floor), so
  `over_255_dropped` is 0 in every emitted sample. No blank TaxiOut on
  non-cancelled rows and no DepDelay fallback.
- 63 of the 13,742,702 kept rows (all airports, from 13,926,960 source rows) have `(CRSDepTime + DepDelay) mod 1440 !=
  DepTime` (`deptime_mismatch` in `ingest_stats.json`). They cluster on the
  DST change days (March and November): DepDelay is elapsed minutes, so across
  the clock jump the key follows elapsed order rather than the local DepTime.
  A few others are plain source inconsistencies (for example, two Allegiant
  rows on 2023-01-02 at AZA and PIA where DepTime is 60 or 120 minutes off
  from CRSDepTime + DepDelay). These rows affect only ordering, never values.

## Policy

- Drop `Cancelled = 1` rows and rows with blank `TaxiOut`.
- **Diverted flights are kept**: they left the gate and took off, so the
  TaxiOut is a genuine surface-movement measurement.
- `TaxiOut` must be a non-negative integer-valued decimal (`"16.00"`), or the
  build fails. Values above 255 do not fit uint8: those rows are dropped and
  counted (`over_255_dropped` per sample in the index, per month in
  `filtered/<id>/ingest_stats.json`).
- Ordering inside an airport-month uses the actual local departure minute,
  `FlightDate ordinal * 1440 + minutes(CRSDepTime) + DepDelay`. Modulo 1440
  this equals `DepTime` (0 mismatches in the 37,540-row authoring probe), but
  it also handles departures delayed past midnight, where `DepTime` wraps to
  `00xx` under the scheduled `FlightDate`, and `DepTime = 2400`. Ties are
  broken by the 0-based data-row index in the source CSV, since file order is
  carrier and flight number. If `DepDelay` were blank, the key falls back to
  `FlightDate + DepTime` and the row is counted (none expected). Times are local
  at the origin, so the repeated hour on the DST fall-back day is ordered by
  local clock.
- Columns are looked up by header name: the header is quoted and ends with an
  empty column.

## Only TaxiOut

TaxiIn, delays, schedule and elapsed-time columns are deliberately not emitted.
They come from the same source file and would be column slices, and
minute-of-day and code columns from this table already appear in the
downstream Third_Transformer BTS scenarios
(`bts_airline_on_time_codes_num16`: dep_minute, wheels_off_minute, delay
groups and others, as 16-bit codes in file order). TaxiOut is arithmetically
WheelsOff minus DepTime. As a stream, though, a per-airport,
time-ordered, small-integer duration sequence is a different signal from those
minute-of-day code columns.

## Source / probe record (2026-12-16)

- HEAD of all 24 `https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_YYYY_M.zip`
  returned HTTP 200. Sizes and Last-Modified (2023-03-28 .. 2025-03-14) are pinned
  in `resources.tsv`. Total 694,112,854 bytes.
- The zip has 2 entries: the CSV (deflate, 2023_1: 27,066,080 compressed,
  243,337,180 bytes uncompressed) and `readme.html`. The header has 110 fields,
  the last of them empty.
- Range-GET prefix of 2023_1 (37,540 rows): 641 cancelled, 0 blank TaxiOut
  among non-cancelled rows, 69 diverted, 9 `DepTime=2400`, 228 departures past
  midnight, 0 non-integer TaxiOut, max 222. Top values are 14, 13, 12 and 15.
- sha256 column of `resources.tsv`: pinned for all 24 zips from the first
  pipeline download (2026-12-16, 694,112,854 bytes, all files passed the size
  and zip-semantics checks). download.sh and verify.sh both enforce it.

## License

US Government work, 17 U.S.C. 105: "Copyright protection under this title is
not available for any work of the United States Government." BTS is a federal
statistical agency within US DOT. Third-party re-users of this table
(delayhistory.com, Netzschleuder `bts_ontime_flights`) record it as public
domain. No BTS-hosted license sentence is pinned, because bts.gov policy pages
refused anonymous fetches.

## Scripts

- `download.sh`: curl with resume (`-C -`, stall-based speed limit) into
  `.part` files. It checks the pinned size and sha256 (when pinned), then runs
  `scripts/validate_zip.py`: PK magic, exact member set, full CRC, required
  header columns, Year/Month of the first rows.
- `build.sh`: runs `scripts/build_taxi_out.py --self-test` on synthetic rows
  (wrap, 2400, ties, cancelled, blank, >255, non-integer), then builds the
  samples, the index and `ingest_stats.json`.
- `verify.sh`: `scripts/verify_taxi_out.py` is an independent datetime-based
  re-derivation of every sample. It compares bytes, index fields and manifest
  totals, requires all 24 months to be realized, and rejects any sample with
  fewer than 10 distinct values or a single value above 50%.
