# USGS Water Data OGC API: Approved 15-Minute River Gage Height, WY2023, Int16

Stage (gage height, parameter `00065`) of rivers and streams, recorded every
15 minutes by USGS streamgages (pressure transducers, bubblers, radar, shaft
encoders) and published at 0.01 ft. Each sample is one gage's Approved
water-year-2023 series (UTC window 2022-10-01T00:00:00Z to
2023-09-30T23:59:59Z, at most 35,040 values), stored as little-endian `int16`
hundredths of a foot.

## Source and license

- API: `https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items`
  (the modernized NWIS Water Data OGC API; the legacy
  `waterservices.usgs.gov/nwis/iv` endpoint now answers 503 and is not used).
- Access is keyless and anonymous. api.data.gov/api-umbrella rate-limits
  keyless clients, so `download.sh` waits at least 5 s between request starts
  and retries HTTP 429/5xx with exponential backoff (30 s doubling, max 900 s,
  9 attempts). No API key is used or embedded.
- License: U.S. Government public domain. The USGS copyright page
  (<https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits>)
  states "USGS-authored or produced data and information are considered to be
  in the U.S. Public Domain." `download.sh` fetches it and fails without that
  sentence.

## Site selection (pinned in `sites.tsv`)

`discover.sh` (`scripts/discover.py`) ran once on 2026-12-16 with about 90
paced metadata requests:

1. `time-series-metadata`: `parameter_code=00065`,
   `computation_identifier=Instantaneous`, `primary=Primary`, giving 13,603
   series at 13,361 locations.
2. Keep series with `statistic_id=00011`, `computation_period_identifier=Points`,
   unit `ft`, no `sublocation_identifier` (drops dam headwater and tailwater
   and similar sub-gages), and a period of record covering all of WY2023.
   Keep locations with exactly one such series: 10,421.
3. `monitoring-locations`: keep `site_type_code=ST` (Stream). This drops tidal
   streams (`ST-TS`), estuaries, lakes and reservoirs, canals and ditches:
   9,722 eligible sites.
4. Take 1,600 evenly spaced entries (`eligible[k*n//1600]`) of the
   station-number-sorted population. USGS station numbers follow hydrologic
   basins, so the subset spans all states and basins (Texas 112,
   California 77, Florida 72, ..., Alaska 18, Hawaii 14, Puerto Rico 13).

`sites.tsv` also stores the `time_series_id`, so each data request names the
exact series and cannot mix series from one site.

The bound comes from keyless rate limiting: 1,600 requests take about
2.5-3 h at the enforced pace (about 7 s per site observed), inside the
driver's 6 h limit. Fetching all
9,722 sites would take more than 13 h.

## Download

One request per site, stored gzip-encoded exactly as received (about 100 KB
per site-year, about 170 MB in total):

```
.../continuous/items?monitoring_location_id=<site>&time_series_id=<id>&parameter_code=00065
    &time=2022-10-01T00:00:00Z/2023-09-30T23:59:59Z&f=csv
    &properties=time,value,approval_status&skipGeometry=true&limit=50000
```

Each response is validated: gzip, exact CSV header `x,y,time,value,approval_status`,
5 columns per row, timezone-aware timestamps inside the window, numeric or empty
values, approval status in {Approved, Provisional, empty}, no duplicate
timestamps. Invalid payloads are retried up to 4 times. Some series listed by
the metadata as covering WY2023 return HTTP 200 with an empty gzip CSV body
(no header, no rows) for the window. That answer is deterministic, so after one
confirming retry the site is recorded as `no_data_empty`. It is not counted as a
failure and is not re-requested on resume. (The first download run spent
about 55 minutes on each such site retrying it as a bad payload, and hit the
6 h limit.) A 15-minute series has at most
35,040 rows, so a response with 50,000 rows means a finer cadence: it is flagged
`truncated_at_limit` and rejected at build. The CSV format carries no `next`
link, so no paging is needed or possible. `download_inventory.json` records
URL, size, SHA-256 and row counts for each site. Re-running resumes.
The run fails if more than 2% of the pinned sites still fail after retries.

## Build rules (one sample per accepted site-water-year)

- Sort rows by time and keep `approval_status == Approved` with a non-empty
  value. Provisional rows are dropped and gaps are not filled.
- Reject the site if:
  - it has more than 35,040 rows (finer than 15 minutes);
  - it has fewer than 28,032 Approved values (80% of 35,040);
  - more than 1% of consecutive steps are not whole multiples of 15 minutes. Rare
    off-grid published readings, such as a field-visit value at :37, are
    kept rather than rejecting the site;
  - any value is off the 0.01 ft lattice;
  - any value is below -2.00 ft or above 327.67 ft (another datum);
  - it has fewer than 20 distinct values;
  - its series shows a semidiurnal tidal signature (`tidal_signature`). With
    integer first differences `d` of the accepted values,
    `den = sum(d[i]^2)`, `n50 = sum(d[i]*d[i+50])`, `n25 = sum(d[i]*d[i+25])`,
    the site is rejected if `den > 0 and 10*n50 > 3*den and n25 < 0`. Lag 50
    steps (12.5 h) is about one M2 tidal period (12.42 h), and lag 25 is about
    half a period. Fluvial series are positive at both lags. The arithmetic is
    exact integer, so build and verify agree bit-exactly. This is a signature
    test on the data, not a USGS flag: these sites are typed `ST`, not `ST-TS`.
    On the current downloads it excludes 13 site-years: USGS-01483700,
    USGS-021720368, USGS-02226160, USGS-02246010, USGS-02306028,
    USGS-02313231, USGS-11311300, USGS-11313405, USGS-11313460,
    USGS-11336790, USGS-11447890, USGS-11455140, USGS-12113390
    (Sacramento-San Joaquin Delta, Altamaha, Withlacoochee, Delaware and
    similar tidal reaches). A few accepted sites sit below the threshold:
    USGS-02414715, USGS-12170300 and USGS-02092554, with lag-50
    autocorrelation 0.16-0.27, likely weak tidal or hydropeaking influence.
- Conversion: `Decimal(value) * 100`, which must be an exact integer, packed as `<h`.
- `filtered/<id>/site_decisions.tsv` gives the decision for every pinned site.

`verify.sh` re-derives every sample with an independent parser (split-based
CSV, float exactness check) and the same rules. It requires byte-identical
samples, matching index and manifest counts, non-constant series, at least
50 samples, and a median of at least 1,000 values.

## Probe evidence (2026-12-16)

Eight sites spread through `sites.tsv` gave 6 accepted, 1 at 5-minute cadence
(50,000 rows) and 1 with only 744 rows. Accepted series had 34-35k values,
ranges such as 178..856 and 1689..2039 hundredths, and 350-630 distinct values.
55-75% of deltas are zero, and most of the rest are ±1/±2. The pre-build
probe estimate was about 1,100-1,300 samples and 75-90 MB.

## Realized output

1,154 samples, 39,806,175 int16 values and 79,612,350 bytes. Decisions for
the 1,600 pinned sites: accepted 1,154, finer_than_15min 231,
incomplete_approved 157, no_data_empty 18, out_of_range 13,
tidal_signature 13, irregular_cadence 11, degenerate 3.

## Novelty and caveats

- Same quantity as the accepted 64-bit `usgs_nwis_gage_height_daily`, which
  holds legacy-waterservices daily means as float64. This recipe uses the
  15-minute instantaneous product (different files, cadence and run/step
  structure), from the new OGC API, stored on its native 0.01 ft lattice as
  int16. This is new content in a known modality, not a new modality.
- Site ranges differ, but every sample shares one unit, one lattice and one
  cadence. Discharge (`00060`) is deliberately excluded.
- Water years are taken on UTC boundaries rather than local-time boundaries.
