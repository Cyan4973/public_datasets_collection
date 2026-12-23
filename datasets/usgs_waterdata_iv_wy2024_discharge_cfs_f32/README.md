# USGS Water Data OGC API: Approved 15-Minute River Discharge, WY2024, Float32

Instantaneous river discharge (parameter `00060`, statistic `00011`,
computation Instantaneous / period Points, Primary series) at USGS
streamgages. The 15-minute stage record goes through each gage's
stage-discharge rating, and USGS publishes the result as decimal text in
ft^3/s, rounded to about 3 significant figures. Each sample is one gage's
Approved water-year-2024 series (UTC window 2023-10-01T00:00:00Z to
2024-09-30T23:59:59Z, at most 35,136 values because 2024 is a leap year),
stored as little-endian IEEE-754 `float32`.

## Source and license

- API: `https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items`
  (the modernized NWIS Water Data OGC API; the legacy `waterservices` endpoint
  is not used).
- Access is keyless and anonymous. api.data.gov/api-umbrella rate-limits
  keyless clients, so `download.sh` waits at least 5 s between request starts
  and retries HTTP 429/5xx with exponential backoff (30 s doubling, max 900 s,
  9 attempts). No API key is used or embedded. Fetch, retry and pacing logic
  is the same as the accepted `usgs_waterdata_iv_gage_height_centift_i16`.
- License: U.S. Government public domain. The USGS copyright page
  (<https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits>)
  states "USGS-authored or produced data and information are considered to be
  in the U.S. Public Domain." `download.sh` fetches it and fails without that
  sentence.

## Site selection (pinned in `sites.tsv`)

`discover.sh` (`scripts/discover.py`) ran once on 2026-12-23 UTC with about
62 paced metadata requests:

1. `time-series-metadata`: `parameter_code=00060`,
   `computation_identifier=Instantaneous`, `primary=Primary`, giving 14,574
   series (all ft^3/s, statistic 00011; 35 had period `Daily` and 37 had a
   sublocation).
2. Keep series with `statistic_id=00011`, `computation_period_identifier=Points`,
   unit `ft^3/s`, no `sublocation_identifier`, and a period of record covering
   all of WY2024. Keep locations with exactly one such series. That gives
   8,995 locations; 4 locations with two qualifying series were dropped rather
   than choosing one or merging them.
3. `monitoring-locations`: keep `site_type_code=ST` (Stream), 8,618 sites.
   Dropped: canals `ST-CA` 157, tidal streams `ST-TS` 87, springs 38, ditches
   `ST-DCH` 32, facility outfalls/diversions 48, estuaries 10, lakes 5.
4. Take 1,400 evenly spaced entries (`eligible[k*n//1400]`) of the
   station-number-sorted population. USGS station numbers follow hydrologic
   basins, so the subset covers every state plus PR, DC and Guam (Texas 92,
   California 77, Colorado 55, New York 52, Florida 52, ..., Alaska 16,
   Hawaii 14, Puerto Rico 12).

`sites.tsv` also stores the `time_series_id`, so each data request names the
exact series and can never mix series from one site.

The site count is bounded by keyless rate limiting. One site-year request
took 3.7-11.8 s in probes (5-minute series are the slowest). That makes
about 3 h for 1,400 sites, which leaves margin inside the driver's 6 h limit
for 429 backoff.

## Download

One request per site, stored gzip-encoded exactly as received (50-160 KB
per site-year, about 140 MB in total):

```
.../continuous/items?monitoring_location_id=<site>&time_series_id=<id>&parameter_code=00060
    &time=2023-10-01T00:00:00Z/2024-09-30T23:59:59Z&f=csv
    &properties=time,value,approval_status,qualifier&skipGeometry=true&limit=50000
```

Paging: the CSV output has no `next` link (only the JSON output carries one,
as a cursor). A uniform 15-minute site-year has at most 35,136 rows, below
`limit=50000`, so one response always holds the whole site-year. A response
can only be truncated if it reaches exactly 50,000 rows. Such responses are
flagged `truncated_at_limit` and rejected as `finer_than_15min` (5-minute
series), so no truncated series is ever emitted.

Each response is validated: gzip, exact CSV header
`x,y,time,value,approval_status,qualifier`, 6 columns per row (the qualifier
may be a quoted list such as `"ESTIMATED,ICE"`), timezone-aware timestamps
inside the window, finite numeric or empty values, approval status in
{Approved, Provisional, empty}, and no duplicate timestamps. Invalid payloads
are retried up to 4 times. An HTTP 200 with an empty body is recorded as
`no_data_empty` after one confirming retry and is not re-requested on resume.
`download_inventory.json` records URL, size, SHA-256 and row counts for each
site. Re-running resumes. The run fails if more than 2% of the pinned sites
still fail after retries.

## Build rules (one sample per accepted site-water-year)

- Sort rows by time and keep `approval_status == Approved` with a non-empty
  value. Provisional rows are dropped and gaps are not filled. Approved values
  with qualifiers (`ESTIMATED`, `ICE`, `FORCEINTERPOLATION`, ...) are kept, and
  their counts are logged (`qualifier_counts` in `samples.jsonl`,
  `kept_qualifiers` in `site_decisions.tsv`, totals in `build_summary.json`).
- Reject the site if:
  - the response has 50,000 rows or more than 35,136 rows (`finer_than_15min`);
  - it has fewer than 1,000 Approved values (`too_few_approved`);
  - fewer than 95% of consecutive Approved steps are exactly 900 s, or more
    than 1% of steps are not positive multiples of 900 s (`not_uniform_15min`).
    This drops 30- and 60-minute series, whose steps are all multiples of
    900 s and would pass an "on-grid" test alone;
  - any value is negative (`negative_value`): index-velocity or tidal reaches.
    The whole site is dropped;
  - any value fails the float32 round trip (`f32_roundtrip_failure`, see
    below);
  - it has fewer than 20 distinct values (`degenerate`);
  - one value makes up at least 80% of points (`dominant_fill_value`), e.g.
    ephemeral gages that are mostly 0.00;
  - its series shows a semidiurnal tidal signature (`tidal_signature`). With
    first differences `d` of the float32 values, `den = fsum d^2`,
    `n50 = fsum d[i]*d[i+50]`, `n25 = fsum d[i]*d[i+25]`, the site is rejected
    if `den > 0 and n50 > 0.3*den and n25 < 0`. This is the same test as the
    gage-height recipe. `math.fsum` is correctly rounded, so build and verify
    agree exactly.
- Conversion: `struct.pack('<f', float(text))`, which rounds to nearest
  binary32. Round-trip rule: if the decimal is an integer below 2^24, the
  float32 must equal it exactly. Otherwise the decimal must have at most 6
  significant digits, and rounding the stored float32 to that many significant
  digits must give back the decimal exactly. Index `min`/`max` are taken from
  the stored float32 values.
- `filtered/<id>/site_decisions.tsv` gives the decision for every pinned site.

`verify.sh` re-derives every sample with an independent parser: line split on
the first five commas, epoch-second steps, and a string-based
significant-digit round-trip check instead of `Decimal`. It applies the same
rules and requires the per-decision counts to match the build, byte-identical
samples, matching index and manifest counts, finite non-negative non-constant
series, at least 50 samples, and a median of at least 1,000 values.

## Probe evidence (2026-12-23 UTC)

Eight pinned sites spread through `sites.tsv`, plus USGS-12340500:

| site | rows | outcome | notes |
|---|---|---|---|
| USGS-01010000 | 21,611 | accepted | 165-25,700 cfs, 852 distinct, 292 ESTIMATED |
| USGS-01656903 | 50,000 | finer_than_15min | 5-minute |
| USGS-02398300 | 17,619 | not_uniform_15min | 30-minute |
| USGS-04066800 | 50,000 | finer_than_15min | 5-minute |
| USGS-06023000 | 17,582 | accepted | 52-532 cfs |
| USGS-07182200 | 33,563 | accepted | 0-8,770 cfs, 1,381 distinct |
| USGS-09044300 | 17,543 | accepted | 0-39.1 cfs, top value 39% of points |
| USGS-11469000 | 35,090 | accepted | 16.5-23,300 cfs, 2,249 distinct |
| USGS-12340500 | 31,581 | accepted | 348-5,600 cfs, 1,647 ICE/ESTIMATED |

Values have 0-2 decimals. Integers dominate above about 100 cfs. All values
round-trip. The expected acceptance rate is about 60-65%, so about 850-900
samples and roughly 90-100 MB of float32 from 1,400 pinned sites.

## Realized output

Build of 2026-12-23 (download: 1,396 site responses, 149,968,101 bytes of
gzip CSV, 4 sites `no_data_empty`):

| decision | sites |
|---|---|
| accepted | 1,057 |
| finer_than_15min (5-minute, 50,000-row responses) | 196 |
| not_uniform_15min (30/60-minute or mixed) | 71 |
| too_few_approved | 28 |
| negative_value | 21 |
| dominant_fill_value | 16 |
| degenerate | 7 |
| no_data_empty | 4 |
| tidal_signature / f32_roundtrip_failure | 0 / 0 |

- 1,057 samples, 34,406,114 float32 values, 137,624,456 bytes.
- Values per sample: min 2,702, median 34,553, max 35,136.
- Range 0 to 327,000 ft^3/s. 112 samples reach 0 (intermittent streams
  that pass the 80% fill screen), and 2 samples stay below 1 ft^3/s.
- Kept qualifier totals (logged, not emitted): ESTIMATED-containing about
  400k values, REVISED 287k, ICE 26.9k (+14.5k ESTIMATED,ICE),
  FORCEINTERPOLATION 34k, REGULATED 35k (one site), DISCONTINUED,ESTIMATED
  35k (one site, entire year estimated), BACKWATER 5.6k; unqualified 33.6M.
- The tidal test rejected nothing because tidal streams (`ST-TS`) were
  already excluded at discovery and negative-flow reaches were dropped first.

## Novelty and caveats

- New quantity locally at 32-bit: instantaneous 15-minute discharge. The
  nearest families hold other statistics or widths: `usgs_nwis_streamflow_daily`
  (daily means, 64-bit), `usgs_nwis_annual_peak_streamflow_cfs_f32` (one peak
  per site-year), `hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32`
  (French daily means), and `usgs_waterdata_iv_gage_height_centift_i16` (the
  stage record from which discharge is computed, but WY2023, 16-bit, a
  different parameter and different files). The scout's Strict v2 feature
  probe put the nearest 32-bit family at fdist 0.525.
- Discharge is a nonlinear (rating-curve) function of stage on the same
  gages. This recipe uses a different water year (WY2024 vs WY2023) and a
  different site subset, so no data object is shared.
- Rivers span many orders of magnitude (0 to more than 1e5 cfs). The
  generation process, the about-3-significant-figure relative precision and
  the unit are the same everywhere, and the float exponent absorbs the scale.
- Water years are taken on UTC boundaries rather than local-time boundaries.
