# EarthScope TA Setra 278 barometer absolute pressure counts (EP/BDO, 40 sps), int32

Native int32 digitizer counts of absolute surface air pressure from USArray
Transportable Array (network `TA`) stations. Each station carried a Setra 278
barometer on the Q330 Environmental Processor (location `EP`, channel `BDO`,
40 samples/s). The published response is a Maclaurin polynomial,
`pressure[Pa] = 80000 + 0.015 * counts`, so one count is 0.015 Pa. The DC
level follows station elevation and weather (realized range +30,934 to
+1,530,153 counts, 80.46–102.95 kPa station pressure; hourly
sea-level-equivalent pressure 96.8–103.4 kPa). On top of it sit synoptic drift, the
semidiurnal pressure tide, wind-gust bursts and microbaroms, with
sample-to-sample noise of a few tens of counts.

- Source: NSF EarthScope (formerly IRIS DMC) FDSN web services, `fdsnws-station`
  (StationXML, `level=response`) and `fdsnws-dataselect`, network DOI
  [10.7914/SN/TA](https://doi.org/10.7914/SN/TA).
- License: CC BY 4.0. The EarthScope data-license page states that "all data
  originating from EarthScope operated facilities will be licensed under the
  Creative Commons Attribution 4.0 International License (CC BY 4.0)". TA was
  operated by IRIS for the NSF EarthScope/SAGE facility. `download.sh`
  re-fetches the page and checks the statement. This is the same basis as the
  accepted `earthscope_ta_hyperion_infrasound_bdf_i32` (same TA EP stations,
  other sensor) and the `earthscope_ta_q330_soh_*` recipes.
- Scope: 52 distinct stations with one UTC day each, 2011–2020 (BDO starts in
  2010), elevations −3 m to 1951 m, contiguous US, Alaska/Yukon and Canada.
- Output: a single primary series,
  `ta_setra278_barometric_pressure_bdo_40sps_counts_i32`. Each sample is one
  contiguous run of a station-day, at least 1 h long. A full day is 3,456,000
  values (13.8 MB), so 52 full days are 718,848,000 bytes.

## Homogeneity

The text channel listing leaves `Scale` empty for BDO because the response is
an `InstrumentPolynomial`, not a gain. `ta_bdo_mseed.py` therefore reads the
StationXML response listing (1,065 TA BDO epochs) and keeps only *standard*
epochs:

- location `EP`, 40 sps
- sensor description exactly `Setra 278 microbarometer/Q330 w/Environmental Proc`
- a response that is only an `InstrumentPolynomial` with coefficients exactly
  `80000.0` and `0.015`, input Pa, output counts

1,054 epochs qualify. Excluded: 4 `Setra 278 microbarometer - High Altitude`
epochs (offset 60000 Pa), 6 epochs whose slope is `0.014999999664723873`,
and one `800 / 1.5e-4` epoch. Each pinned station-day must lie inside exactly
one EP epoch, which must be standard and match the pinned start/end
(`check-station`, run by `download.sh`, `build` and `verify`). The 1 sps `LDO`
decimation and the `BDF`/`LDF` infrasound channels are never touched; the
parser rejects any record that is not `TA.<sta>.EP.BDO` at exactly 40 sps.

DC offsets differ by station because they encode absolute pressure (elevation).
The count lattice, scale and digitizer are the same for every sample.

## Selection (`discover.sh`, `selection.tsv`, `probe_report.txt`)

1. For each of the 921 stations with a standard epoch of at least 30 full UTC
   days, take its longest standard epoch and a day placed inside it by the
   stride `1 + (k*7919 + 104729) mod (ndays-2)` (k = station ordinal in code
   order), so seasons mix.
2. Most BDO sites are low-lying (the TA was in the eastern US in 2011–2015),
   so 14 probes go to the stations at ≥ 1000 m, evenly over their assigned
   days. The other 50 are spread over the year bins 2010–11, 2012, 2013,
   2014–15, 2016, 2017, 2018–20 (equal shares, redistributing what thin bins
   cannot use) and evenly over elevation rank inside each bin.
3. One small dataselect POST per station-day fetches three 2-minute windows
   (02:00, 10:00, 18:00 UTC). A single POST with all 192 windows returned
   HTTP 504 repeatedly. A station-day passes only if every window holds at
   least 90% of its samples, ≥ 40 distinct counts, a dominant value ≤ 20%, no
   constant run over 400 samples and only counts inside the probe-time
   plausibility window. `plan` now also applies the rated range
   [0, 2,000,000] and the elevation-consistency rule (below) to each window
   median.
4. 56 of 64 passed the probe. 342A (2011-03-03) was a flat-lined barometer
   (7 distinct counts per window); 7 station-days had no data (HTTP 204).
   After acceptance review, 4 more were removed from `selection.tsv`
   because their counts are not valid pressure (see *Dropped days*), leaving
   52.
5. TASM and TASN share one site (1862 m) but have different days
   (2012-07-31, 2013-03-21).

## Decode (`scripts/ta_bdo_mseed.py`, pure standard library)

Adapted from the accepted BDF recipe's decoder; the stream, rate and Steim2
checks stay strict and are now module constants (`TA`/`EP`/`BDO`, 40 sps).

- Each record must be stream `TA.<sta>.EP.BDO`, carry blockette 1000 with
  encoding 11 (Steim2) and big-endian word order, have an exact 40 sps rate
  from the SEED factor/multiplier pair, and pass the Steim2 reverse
  integration constant (Xn) check on every record. A text body (such as the
  361-byte no-data reply) fails the SEED header check; `download.sh` also
  maps HTTP 204/404 to an empty no-data marker.
- An unapplied time correction is added to the record start (SEED 2.4).
- Times are integer 100-µs ticks; one sample is 250 ticks. Records are sorted
  by start time and concatenated while each start lies within half a sample
  of the predicted start; a larger gap or an overlap starts a new run. Runs are
  trimmed to the samples timed inside `[day, day+1)`.
- A run is kept if it has at least 144,000 values (1 h) and is not degenerate:
  constant (max |Δ| = 0), fewer than 500 distinct counts, one value above 5%,
  an identical run longer than 400 samples (10 s, a stuck sensor), or any
  count outside the Setra 278 rated range [0, 2,000,000] (800–1100 hPa; the
  80000 Pa polynomial offset is the floor of the range, and higher sites need
  the excluded 60000 Pa "High Altitude" variant).
- **Elevation consistency.** For every full 144,000-value hour from the run
  start, the median count `c` gives `p = 80000 + 0.015·c` Pa, reduced to sea
  level as `p_sl = p / (1 − 2.25577e-5·elevation_m)^5.25588` (elevation from
  `selection.tsv`). The run is dropped if any hour's `p_sl` is outside
  [94000, 105000] Pa (reason `pressure inconsistent with station elevation`).
  This runs inside `decode_day`, so `download.sh` (inspect), build and verify
  all apply it; verify also recomputes it independently with
  `statistics.median` and fails on any violation. The index records each
  sample's hourly sea-level min/max.
- Dropped runs and their reasons are counted in
  `filtered/<id>/ingest_stats.json`. A healthy calm day has
  ~10k–31k distinct counts, ≥ 600 distinct counts per hour and a longest
  constant run of about 5 samples.
- Output values are written little-endian as int32, without scaling. Index
  statistics (`min_value`, `max_value`, `distinct_values`, `max_abs_delta`,
  `max_identical_run`, …) are computed from the stored int32 words; the index
  also gives the pressure range in Pa.

`verify.sh` re-decodes every payload and compares the sample bytes, reads the
stored words back independently, recomputes and checks every index field,
rejects short, degenerate or duplicate samples, checks that the sample
directory matches the index exactly, that at least 20 stations are realized,
and that the manifest totals match.

The self-test (run by all three scripts) covers synthetic Steim2 records with
all 7 packing types, 30-bit jumps, negative X0, sub-sample jitter, gap and
overlap splits, day trimming at both ends, corruption, truncation, a text
body, foreign channel (BDF, LDO), location and rate, the quality rules, and a
synthetic StationXML listing exercising the sensor/polynomial/unit/epoch rules.

## Notes and risks

- Counts span 30,934 to 1,530,153 (up to 22 bits signed); all but the
  lowest-pressure stretches at the ~1.9 km sites exceed int16, so int32 is the
  native width.
- Nearest local families: `earthscope_ta_hyperion_infrasound_bdf_i32` (same
  stations and digitizer, but a zero-mean acoustic signal from a different
  sensor), `earthscope_4p_mt_magnetic_field_counts_i32`,
  `earthscope_pb_borehole_strain_counts_i32`. zlsim Strict v2 gate on the
  final 52-sample build: verdict OK, not redundant, no sibling clones. Nearest
  neighbour `earthscope_4p_mt_magnetic_field_counts_i32` LFN at fdist 0.231,
  d_bf 0.233 (thresholds 0.15 / 0.05); next MT LFZ at fdist 0.298. Best ratio
  5.59 (`zl.delta_int`).
- Dropped days (acceptance review, removed from `selection.tsv` and
  `observed_pins_2026-12-23.tsv`; the current rules reject each of them):
  - S22A 2019-01-10 (2626 m): the sensor is below its rated range there
    (88.7–89.0 kPa read vs ~73.5 kPa true; ~122 kPa at sea level).
  - J04D 2011-07-27 (1948 m): 91% of values below 0 counts; the station got
    the High Altitude sensor a month later.
  - K50A 2014-01-28 and S56A 2014-02-21: jitter stays uniformly heavy all day,
    at sensor-fault level, and hourly sea-level-equivalent pressure reaches
    106–107 kPa.
- N19K, L14K and S12K hold real wind noise but physically consistent levels,
  so they stay.
- `expected_values` in `selection.tsv` pins the in-day value count of every
  station-day (all 3,456,000 on the 2026-12-23 download) and is enforced.
  Observed payload sizes and SHA-256 values are recorded in
  `observed_pins_2026-12-23.tsv` (174,870,528 bytes for 52 payloads) but not
  enforced, because the service may repack records.
- Realized output: 52 samples, all full uninterrupted days (no gaps, no
  dropped segments), 718,848,000 bytes; 10,209–133,896 distinct counts per
  sample, longest identical run 7 samples.
