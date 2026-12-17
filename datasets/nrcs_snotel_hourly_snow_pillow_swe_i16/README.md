# nrcs_snotel_hourly_snow_pillow_swe_i16

Hourly snow water equivalent (element `WTEQ`, start-of-period value) from the
snow pillows of the USDA NRCS SNOTEL network (`SNTL` only; no SCAN, SNOLITE or
snow courses). Values are published in inches on an exact 0.1-inch lattice and
stored as signed `int16` tenths of an inch. One sample per station and water
year (Oct 1 to Sep 30), WY2022 to WY2024, at the native hourly cadence (never
resampled).

## Source and license

- Endpoint: NRCS National Water and Climate Center Report Generator, `view_csv`
  (`https://wcc.sc.egov.usda.gov/reportGenerator/`). This is the same endpoint
  the accepted sibling `nrcs_snotel_hourly_snow_depth_u8` uses. That sibling
  requests element `SNWD` (ultrasonic depth sensor). This recipe requests
  element `WTEQ` (snow pillow), which comes in a separate per-station report,
  so it is not a column slice of the sibling's files.
- Station list: `sntl_stations_20261216.csv` holds the 934 SNTL stations
  (`Station Id,State Code,Elevation`). These are the non-comment rows of
  `customMultipleStationReport/daily/start_of_period/network="SNTL"|name/0,0/stationId,state.code,elevation`,
  exported on 2026-12-16. The file is byte-identical to the sibling's
  2026-10-09 pin (sha256 `c6af534e…b6b4`) and is pinned by sha256.
  `download.sh` also fetches the live list and logs any differences, for
  provenance.
- Per-station request:
  `customSingleStationReport/hourly/start_of_period/<id>:<ST>:SNTL|id=""|name/2021-10-01,2024-09-30/WTEQ::value`.
- License: public domain. The data.gov entry "SNOwpack TELemetry Network
  (SNOTEL)" (publisher NRCS) lists
  `license https://www.usa.gov/publicdomain/label/1.0/` and
  `Access Level public`. This is a U.S. federal government work, and the
  accepted sibling cites the same evidence for the same endpoint.

## Pipeline

1. `download.sh` makes one curl GET per pinned station. It waits 1 s between
   requests (`SNOTEL_SLEEP_SECONDS`) and uses curl retries. Stalls are caught
   with `--speed-limit/--speed-time`; there is no hard `--max-time`. Each
   response is checked by `scripts/snotel_wteq.py check`. A valid response has:
   - the NRCS banner and `Reporting Frequency: Hourly`
   - the element line `Snow Water Equivalent … Inches … WTEQ`
   - the exact header `Date,Snow Water Equivalent (in)`
   - a site line naming the station
   - the confirmed date range
   - only well-formed `YYYY-MM-DD HH:MM,<number or empty>` rows

   Comment-only replies (`Stations do not exist <id>:<ST>:SNTL`) and
   header-only replies count as `nodata`; they are logged and skipped, not
   treated as errors. Any other payload (HTML, empty body, truncated or
   malformed rows) is retried and then aborts the script. Size and sha256 of
   every response go to `download_plan.tsv`. Re-runs reuse files that already
   validate. Expect 934 requests and about 430 MB. The 2026-12-16 run took
   about 1 h 45 min.
2. `build.sh` runs the parser self-test and then, for each station file:
   - skips `#` lines and drops hours with no row or an empty value
   - assigns each row to its water year
   - converts each value with `code = value × 10`, which must be exactly
     integral
   - applies the fixed inclusion rules below
   - writes `samples/<id>/snotel_wteq_hourly_i16/<ST>_<id:04d>_wy<YYYY>.bin`
     (little-endian int16), plus a matching auxiliary
     `snotel_wteq_hour_offset_u16` file holding hours since Oct 1 00:00 local
     standard time

   Every station-year decision is listed in
   `filtered/<id>/station_year_stats.tsv`, and the totals are in
   `build_summary.json`.
3. `verify.sh` re-parses every source CSV with a separate code path (the `csv`
   module, `decimal.Decimal` for the tenths conversion, and ordinal-minute
   arithmetic). It re-checks the recorded sha256 and size of every response
   and re-derives the inclusion decisions. It then checks:
   - all bytes match exactly
   - index fields and stored-dtype min/max are right
   - manifest counts match
   - there are no stray files, constant samples or duplicate samples
   - the repository floors are met

   It writes the mode, zero and zero-delta share of every sample to
   `filtered/<id>/verify_mode_share.tsv`.

## Inclusion rules (fixed before download)

The rules are the sibling's, adapted to the tenths lattice, and apply per
station and water year:

- at least 1,000 valid hours
- every value an exact multiple of 0.1 in, and its tenths code within int16.
  Any violation excludes the whole station-year; nothing is rounded or
  clamped.
- at least 2 distinct values, which drops all-zero years
- the most frequent value covers at most 80% of the valid hours. This drops
  snow-free years and stuck pillows. Flat-zero summers count toward the mode,
  and station-years that exceed the share are dropped, not padded.

Negative values (pillow drift below zero) are kept as published.

## Probe (2026-12-16, before download)

- Thirteen stations were fetched, one or more per state (CA, WA, CO, UT, MT,
  ID, OR, WY, AK, NM, AZ, NV). 12 returned data; `515:MT` replied
  `Stations do not exist`.
- Data responses ran 412-553 KB each.
- All values were exact tenths, with no negatives in these 36 station-years.
  Maxima ran from 3.5 in (921:NM) to 85.0 in (679:WA).
- Mode share per station-year ran 0.05-0.61. The mode was zero in practically
  all of them.
- 68-89% of hour-to-hour steps were zero.
- An early Strict v2 gate (`tools/autocollect/strict_v2.py gate`) on these 36
  probe station-years gave verdict `STRONG`. The nearest family was
  `tr_ood:statsbomb_event_possession` at fdist 0.55, then
  `noaa_rstn_sagamore_hill_rsp_1s_flux_i16` at 0.61. The GHCN WESD families
  were not among the nearest five. There were no fill warnings.

## Realized scope

Build of 2026-12-16 (download run 2026-12-16, 6,212 s):

- 934 pinned stations were requested. 877 returned hourly WTEQ and 57 were
  `nodata`. Nine transient HTTP 500 errors and one 403 were absorbed by curl
  retries, and every final payload validated. The hourly CSVs total
  429,576,406 bytes.
- Station-year decisions: 2,574 included, 53 `too_few_hours` (< 1,000 valid
  hours) and 4 `mode_dominated` (mode share > 0.80). No station-year failed
  the exact-tenths or int16 checks.
- By water year: WY2022 853, WY2023 859, WY2024 862. By state: UT 409, CO 343,
  MT 282, WY 264, ID 255, OR 242, WA 231, AK 147, NV 136, CA 103, NM 87,
  AZ 69, SD 6.
- Primary `snotel_wteq_hourly_i16`: 2,574 samples, 20,057,249 values,
  40,114,498 bytes. Sample length runs 1,242-8,784 values, median 8,341.
  The auxiliary hour-offset series has the same counts and bytes.
- Codes run from 0 to 12,759. No negative values occurred. Mode share per
  sample: p50 0.25, p90 0.43, max 0.77. Median zero-delta share 0.80.
- Two station-years hold provisional spikes far above physical SWE: 1113:UT
  WY2024 reaches 1275.9 in and 651:OR WY2024 reaches 458.3 in. The next
  largest maximum is 167.3 in (1314:OR WY2023). The spikes are kept as
  published under the declared policy, because they are valid tenths within
  int16.
- Strict v2 gate on the full output gave verdict `STRONG`, with no redundant
  series, sibling clones, fill warnings or interleave warnings. Nearest
  families by fdist: `tr_ood:statsbomb_event_possession` 0.42,
  `noaa_rstn_sagamore_hill_rsp_1s_flux_i16` 0.50, `tr_ood:statsbomb_event_minute`
  0.52, `tr_train:appl_pressmmhg` 0.55. None is a clone.
- `gate.py` passes with no warnings.

## Caveats

- Hourly SNOTEL data are provisional (QA flags R/P) and not fully
  quality-controlled. Pillow noise (±0.1 in dither), spikes and dropouts are
  kept as published.
- The source is live, so a later re-download can differ slightly as provisional
  data are revised. `verify.sh` checks against the hashes recorded at download
  time.
- Related local families:
  - `noaa_ghcn_daily_wesd_by_station` (GHCN-Daily WESD, daily, airport
    stations) and `nsidc_snodas_masked_swe_i16` (gridded model/assimilation
    SWE). Downstream has `ghcn_wesd`, which is daily, and GHCN ingests SNOTEL
    WESD, so daily snapshots of some of the same pillows exist downstream.
    This recipe keeps the native hourly cadence, which makes it a different
    regime: long flat runs, ±1-tenth dither and diurnal transducer noise.
  - `nrcs_snotel_hourly_snow_depth_u8`: same network and portal, but a
    different sensor (ultrasonic depth), quantity, unit and width.
- The download is about 10x the primary output, because each CSV carries
  timestamps and a comment block. No leaner public endpoint exists: the AWDB
  REST API returned 403 during the sibling's scouting.
