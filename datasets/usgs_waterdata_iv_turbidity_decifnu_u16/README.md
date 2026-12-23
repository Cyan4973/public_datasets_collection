# USGS Water Data OGC API: Approved 15-Minute River Turbidity (FNU), WY2023, UInt16 Deci-FNU

In-situ river turbidity (parameter `63680`, Formazin Nephelometric Units)
measured every 15 minutes by USGS water-quality sondes. The sensors follow
ISO 7027: near-infrared light (780-900 nm) with detection at 90 degrees.
Each sample is one monitoring location's Approved water-year-2023 series
(UTC window 2022-10-01T00:00:00Z to 2023-09-30T23:59:59Z, at most 35,040
values), stored as little-endian `uint16` counts of 0.1 FNU.

The process has a low baseline of a few FNU, with storm and sediment pulses
of hundreds to over a thousand FNU. The series are bursty and heavy-tailed.

## Source and license

- API: `https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items`
  (the modernized NWIS Water Data OGC API).
- Access is keyless and anonymous. api.data.gov/api-umbrella rate-limits
  keyless clients. `download.sh` waits at least 5 s between request starts.
  It retries HTTP 429/5xx with exponential backoff: 30 s, doubling to at
  most 900 s, over 9 attempts. No API key is used or embedded. The fetch,
  retry, pacing and resume logic is the same as in the accepted
  `usgs_waterdata_iv_gage_height_centift_i16` and
  `usgs_waterdata_iv_wy2024_discharge_cfs_f32` recipes.
- License: U.S. Government public domain. The USGS copyright page
  (<https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits>)
  states "USGS-authored or produced data and information are considered to be
  in the U.S. Public Domain." `download.sh` fetches that page and fails if
  the sentence is missing.

## Site selection (pinned in `sites.tsv`)

`discover.sh` (`scripts/discover.py`) ran once on 2026-12-23 and made 6
paced metadata requests:

1. `time-series-metadata` with `parameter_code=63680`,
   `computation_identifier=Instantaneous` and `primary=Primary` returned
   1,858 series at 1,539 locations.
2. Keep series with `statistic_id=00011`, `computation_period_identifier=Points`,
   unit `_FNU`, no `sublocation_identifier`, and a period of record covering
   all of WY2023. Keep locations with exactly one such series: 614.
   Six locations had two qualifying series, and both of their series were
   dropped rather than choosing one or merging them, so no site contributes
   two series: USGS-01362200, USGS-03067510, USGS-05537980, USGS-09363500,
   USGS-16247100, USGS-295554095093402.
3. `monitoring-locations`: keep `site_type_code=ST` (Stream), leaving 540
   sites. Dropped: tidal streams `ST-TS` 16, lakes 16, estuaries 11,
   stormwater facilities `FA-STS` 11, canals `ST-CA` 10, wells 4, springs 3,
   combined outfalls 2, ditch 1.
4. All 540 eligible sites are pinned, with no subsampling. They cover 44
   states and DC, plus one USGS-operated transboundary site that the API
   lists under British Columbia (USGS-12170350, Skagit basin). The largest
   counts are New York 55, Georgia 51, California 46, Virginia 34,
   Colorado 34, Pennsylvania 32 and Oregon 32.

`sites.tsv` also stores each site's `time_series_id`, so every data request
names one exact series.

## Download

There is one request per site. Each response is stored gzip-encoded exactly
as received, at about 30-125 KB per site-year. The 540 sites should total
about 60 MB and take about 1 h, at about 6-7 s per request in probes.

```
.../continuous/items?monitoring_location_id=<site>&time_series_id=<id>&parameter_code=63680
    &time=2022-10-01T00:00:00Z/2023-09-30T23:59:59Z&f=csv
    &properties=time,value,approval_status,qualifier&skipGeometry=true&limit=50000
```

The CSV output has no paging link. A uniform 15-minute site-year has at most
35,040 rows, so one response always holds it. A response with 50,000 rows is
flagged `truncated_at_limit` and rejected at build as `finer_than_15min`, so
a truncated series is never emitted.

Each response is checked for:

- gzip encoding;
- the exact CSV header `x,y,time,value,approval_status,qualifier`;
- 6 columns per row (the qualifier may be a quoted list);
- timezone-aware timestamps inside the window;
- approval status in {Approved, Provisional, empty};
- no duplicate timestamps.

Non-numeric value text is not treated as a transport error. It is kept and
rejects the site at build (`non_numeric_value`). An invalid payload is
retried up to 4 times. An HTTP 200 with an empty body is recorded as
`no_data_empty` after one confirming retry and is not requested again on
resume. `download_inventory.json` records the URL, size, SHA-256 and row
counts for each site. Re-running resumes. The run fails if more than 2% of
the pinned sites still fail after retries.

## Build rules (one sample per accepted site-water-year)

- Sort rows by time. Keep rows with `approval_status == Approved` and a
  non-empty value. Provisional rows are dropped, gaps are not filled, and
  native time order is kept.
- Approved values with qualifiers keep their published value. The qualifier
  counts are logged, not emitted: `qualifier_counts` in `samples.jsonl`,
  `kept_qualifiers` in `site_decisions.tsv`, and totals in
  `build_summary.json`. One probed site reported `LESSTHAN` (censored at a
  0.3 FNU floor) on 40% of its values. That site failed the cadence rule
  (10-minute data). Any site where one value makes up 80% or more of the
  points is dropped.
- Reject the whole site if:
  - the response has 50,000 rows or more than 35,040 rows (`finer_than_15min`);
  - it has fewer than 1,000 Approved values (`too_few_approved`);
  - fewer than 95% of consecutive Approved steps are exactly 900 s, or more
    than 1% of steps are not positive multiples of 900 s (`not_uniform_15min`).
    This drops 5-, 10-, 30- and 60-minute series, and series with
    clock-offset segments, such as a week of readings at :52/:53 interleaved
    with on-grid readings;
  - any value is not a plain decimal (`non_numeric_value`);
  - any value is negative (`negative_value`);
  - any value is not an exact multiple of 0.1 FNU (`finer_than_0p1_fnu`).
    This means more than one significant decimal digit: `2.50` is accepted
    as 25;
  - any value is above 6553.5 FNU, the uint16 limit (`above_6553p5_fnu`);
  - any value is off the reporting lattice (`off_3sf_lattice`, see below);
  - it has fewer than 20 distinct values (`degenerate`);
  - one value makes up at least 80% of points (`dominant_fill_value`);
  - it shows a semidiurnal tidal signature (`tidal_signature`). With integer
    first differences `d` of the codes, `den = sum d^2`,
    `n50 = sum d[i]*d[i+50]` and `n25 = sum d[i]*d[i+25]`. The site is
    rejected if `den > 0 and 10*n50 > 3*den and n25 < 0`. This is the same
    test as in the gage-height recipe, computed in exact integers.
- Conversion: the code is `Decimal(value) * 10`, which must be an exact
  integer, packed as `<H`. For example, 2.9 gives 29, 236 gives 2360 and
  1250 gives 12500. No float arithmetic is involved.
- Reporting lattice. USGS publishes turbidity to 3 significant figures, as
  one reporting rule: 0.1 FNU below 100 FNU, 1 FNU from 100 to 999 FNU, and
  10 FNU from 1,000 FNU. In codes, values from 1000 to 9999 must be multiples
  of 10, and values of 10000 and above must be multiples of 100. The lattice
  therefore coarsens with magnitude by design. This is a property of the
  published values, not a mix of regimes, and every value is checked.
- `filtered/<id>/site_decisions.tsv` gives the decision for every pinned site.

`verify.sh` re-derives every sample with an independent parser. It splits
each line on the first five commas, uses epoch-second steps, and converts
decimals to deci-FNU with string digit arithmetic rather than `Decimal`. It
applies the same rules and requires:

- per-decision counts that match the build;
- byte-identical samples;
- matching index and manifest counts;
- no duplicate site or `time_series_id`;
- no constant series;
- at least 50 samples, with a median of at least 1,000 values.

The parsers were self-tested before download. They agree on the 7 probe
responses and on 16 synthetic payloads covering every rejection reason, the
lattice edges (1250 accepted, 1255 and 105.3 rejected, 6550 accepted, 6560
rejected), trailing zeros, `-0.0`, exponent text and quoted qualifier lists.

## Probe evidence (2026-12-23)

Seven sites spread through `sites.tsv`:

| site | rows | outcome | notes |
|---|---|---|---|
| USGS-01104455 | 9,099 | not_uniform_15min | 10/1/2-minute steps, 3,642 LESSTHAN at 0.3 |
| USGS-01608500 | 32,676 | accepted | 0.2-272 FNU, 545 distinct |
| USGS-02344630 | 31,916 | accepted | 1.3-53.3 FNU |
| USGS-05517000 | 32,223 | accepted | 1.0-243 FNU, 973 distinct |
| USGS-08062500 | 33,233 | not_uniform_15min | 0.6-1,250 FNU; one week of :52/:53 readings interleaved |
| USGS-11501000 | 31,939 | accepted | 0.6-78 FNU |
| USGS-453040123065201 | 17,201 | not_uniform_15min | 30-minute |

Every value above 100 FNU was an integer, and every value above 1,000 FNU
was a multiple of 10. No probed value was off the lattice. All rows were
Approved. With about 4 accepted sites in 7, the expected output is about
300-350 samples of about 32k values, roughly 20 MB of uint16.

## Realized output

Build of 2026-12-23: 386 samples, 11,067,382 uint16 values and 22,134,764
bytes, from 55.3 MB of stored responses (513 non-empty responses plus the
rights page). Decisions for the 540 pinned sites:

| decision | sites |
|---|---|
| accepted | 386 |
| not_uniform_15min | 73 |
| finer_than_15min | 48 |
| no_data_empty | 27 |
| too_few_approved | 4 |
| negative_value | 2 |

No site was rejected as `non_numeric_value`, `finer_than_0p1_fnu`,
`above_6553p5_fnu`, `off_3sf_lattice`, `degenerate`, `dominant_fill_value`
or `tidal_signature`. Every Approved value at the sites that passed the cadence
rules sat on the 3-significant-figure lattice. The two `negative_value` sites
(USGS-07061270 and USGS-07061290) publish Approved values such as `-0.4` and
`-0.0`. `no_data_empty` sites have a time series whose period of record
covers WY2023, but the API returns no rows for the window.

- Values per sample: minimum 2,642, median 31,883 (the mean of the two
  middle samples; `verify.py` reports the upper middle, 31,916), maximum 35,013.
  Distinct codes per sample: minimum 58, median 920.
- Codes range from 1 to 43,500 (4,350 FNU). 93 samples reach 1,000 FNU or more
  (codes >= 10,000, on the 10 FNU lattice).
- The accepted sites cover 38 states plus British Columbia
  (USGS-12170350). The largest counts are Georgia 51, New York 50,
  Pennsylvania 30, California 29, Colorado 26 and Washington 20.
- Kept qualifier totals over all 11,067,382 values: none 10,887,656;
  LESSTHAN 65,317; REVISED 63,081; URBAN 25,324;
  FORCEINTERPOLATION 10,916; GREATERTHAN 9,262; DEBRIS 4,921; EQUIP 1,311;
  SEASONAL 1,110; ZEROFLOW 789; ICE 385; MAINT 7. A value with several
  tags counts once under each tag.
- Censored values are kept at their published value, so some samples have
  flat runs:
  - LESSTHAN appears at 34 sites. Two sites have it on most of their values:
    USGS-01478100 (61%) and USGS-10129900 (58%). Both are below the 80%
    dominant-value cut.
  - GREATERTHAN (sensor ceiling) appears at 17 sites. It reaches 21% at
    USGS-09153270 and 16% at USGS-09095300 (Colorado River basin).
  - FORCEINTERPOLATION (values USGS interpolated during review) reaches 17%
    at USGS-04206425. It appears at 11 sites, mostly in Ohio.

  Per-site qualifier counts are in `samples.jsonl` (`qualifier_counts`) and
  `site_decisions.tsv`.

## Novelty and caveats

- New quantity. Turbidity appears nowhere in the local corpus. The closest
  USGS water-quality families (`usgs_nwis_dissolved_oxygen_daily`,
  `_ph_daily`, `_specific_conductance_daily`, `_water_temperature_daily`) are
  daily float64 means of other parameters.
- This is the third recipe on the same OGC API endpoint. It uses a different
  parameter, sensor and physical process from gage height (`00065`, WY2023,
  int16) and discharge (`00060`, WY2024, float32). Some sites may also host
  stage gages, but no data object is shared.
- The scout's Strict v2 feature probe placed the nearest 16-bit family at
  fdist 0.265.
- Turbidity sondes foul and drift. USGS review corrects or deletes bad
  periods before approval, which is why only Approved values are used. The
  remaining gaps are left as they are.
- Water years are taken on UTC boundaries rather than local-time boundaries.
