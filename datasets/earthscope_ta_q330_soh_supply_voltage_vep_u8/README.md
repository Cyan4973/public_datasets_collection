# EarthScope USArray TA: Q330 state-of-health supply voltage (VEP), 2013 station-years, uint8

Native integer counts of the **datalogger input supply voltage** of unattended
USArray Transportable Array (network `TA`) seismic stations, as recorded by
the Quanterra Q330 state-of-health channel `VEP` (empty location code,
0.1 samples/s, 6.66667 counts per volt = 150 mV per count). One sample is one
station's complete calendar year 2013 (up to 3,153,600 values), decoded from
the miniSEED served by the NSF EarthScope (formerly IRIS DMC) FDSN web
services.

At these stations the Q330 runs from a 12 V battery bank charged by solar
panels, so the stream shows diurnal charge/discharge cycles (daily ranges of
11-18 counts in the probe), charge-controller regulation plateaus,
weather-driven multi-day discharges, seasonal drift and battery ageing, with
±1-2 count dithering at the 10 s cadence. Values are about 75-99 counts
(11-15 V).

## Source and license

- Station metadata: `fdsnws/station/1/query?net=TA&cha=VEP&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01`
  (659 epochs at 651 stations, all at scale 6.66667 counts/V and 0.1 sps).
- Data: `fdsnws/dataselect/1/query?net=TA&sta=<sta>&loc=--&cha=VEP&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00&nodata=404`,
  one request per station-year.
- License: CC BY 4.0. The EarthScope data-license page
  (<https://www.unavco.org/data/policies_forms/data-policy/data-license.html>)
  states that "all data originating from EarthScope operated facilities will
  be licensed under the Creative Commons Attribution 4.0 International License
  (CC BY 4.0)". The TA was built and operated by IRIS for the NSF
  EarthScope/SAGE facility. `download.sh` re-fetches the page and fails if
  that text disappears. This is the same basis as the accepted
  `earthscope_ta_hyperion_infrasound_bdf_i32` recipe (same network, different
  channel and quantity).
- Citation: IRIS Transportable Array (2003). USArray Transportable Array.
  International Federation of Digital Seismograph Networks.
  doi:[10.7914/SN/TA](https://doi.org/10.7914/SN/TA).

## Selection

`selection.tsv` (made by `discover.sh`, `ta_vep_mseed.py plan --count 100`)
pins 100 stations. Candidates are the 222 TA stations whose only 2013 VEP
epoch is a standard `Quanterra 330 ...` epoch (6.66667 counts/V, units V,
0.1 sps, empty location code) spanning all of 2013. The first 100 in
station-code (alphabetical) order are pinned, `060A` .. `K48A`. They cover
about 70 eastern-US stations, 20 Pacific Northwest / northern California
stations, a few southwestern and central reference stations, and one
Yukon/Alaska station. 97 stations use "Quanterra 330 Linear Phase
Composite", 2 use "330HR" and 1 uses "Below 100". The VEP SOH channel has the
same scale and rate in all of them.

`download.sh` handles responses that carry no usable data as follows:

- HTTP 204/404 responses, and HTTP 200 bodies that do not decode as
  `TA.<sta>.--.VEP` miniSEED, become empty marker files. The station is
  recorded in `downloads/<id>/missing_stations.tsv` and skipped.
- The run fails if more than 10 payloads in it are invalid, since that
  points at a decoder or service fault.
- Any other HTTP error is fatal, so a re-run resumes.

The calibration probe (`probe_stats_2026-12-20.txt`) took two one-day windows
(2013-04-15 and 2013-10-15) for all 222 candidates, about 4.4 MB. Nearly
every station is solar-active, with 13-22 distinct values per two days and
daily ranges of 11-18 counts. `M65A` (not among the pinned stations) is a regulated or float-charged site
with 3 values and a daily range of 1, and is the kind of station-year the
quality screen rejects. One full-year probe (TA.121A, 3,485,696 bytes, 851
records of 4096 bytes) decoded to exactly 3,153,600 values in one segment:
range 79-96, 18 distinct values, xz -9 ratio 0.155.

Only VEP is collected. The sibling SOH channels are left out: VEC (system
current), VEA, VKI (2-valued temperature), VCO, LCQ (clock quality, 99%
constant) and VM* (mass positions, constant).

## Decode and policy (`scripts/ta_vep_mseed.py`, pure standard library)

- miniSEED 2.4: a 48-byte big-endian fixed header and blockette 1000. The
  encoding must be 10 (Steim1) or 11 (Steim2) and the word order big-endian.
  Record lengths are 2^8..2^16 (TA uses 512 and 4096). The SEED rate pair
  must be within 1e-4 of 0.1 sps: 512-byte records carry -32759/3276 =
  0.1000031, 4096-byte records carry -10/±1. The stream must be
  `TA.<sta>.--.VEP`. An unapplied time correction is added.
- Steim frames: X0 forward constant, first differences (all three Steim1 and
  all seven Steim2 packings), and an Xn reverse-constant check on every
  record.
- Assembly: records are sorted by start time (100 µs ticks). A record that
  starts within 5 s (half a sample) of the predicted next time continues the
  current segment. A later start is a gap: a new segment begins and nothing
  is interpolated. An earlier start is an overlap: the already-covered
  samples are dropped, and any that differ from the kept values are counted.
  Segments are trimmed to `[2013-01-01, 2014-01-01)` and concatenated in
  time order. The index records `segment_count`, `gaps`, `gap_seconds`,
  `overlap_*` and `completeness`.
- A station-year is kept only if:
  - it holds at least 90% of 3,153,600 values;
  - every value is in 0..255;
  - it has at least 8 distinct values;
  - no single value covers 60% or more of the year;
  - at least 50% of its covered days (days with at least 4,320 values) have a
    max-min of at least 2 counts. This rejects float-charged, regulated or
    dead-bus sites.

  Rejections and their reasons go to `filtered/<id>/ingest_stats.json`.
- Output: one uint8 sample per kept station-year,
  `samples/<id>/ta_q330_soh_supply_voltage_vep_counts_u8/TA_<sta>_VEP_2013.bin`,
  plus `index/<id>/samples.jsonl` with the standard fields and per-sample
  station metadata, value statistics, source and sample sha256.
- `verify.sh` re-decodes every pinned source and requires byte equality with
  each sample. It re-checks completeness and degeneracy on the stored bytes,
  compares every index field, rejects samples that are indexed but not
  derivable and identical-byte duplicates, and checks the manifest totals.
- `selftest` (run by every script) round-trips 80 random Steim1/Steim2
  payloads covering every packing, x0/xn and 30/32-bit jumps. It also checks
  synthetic 512- and 4096-byte records with both encodings and all three
  rate pairs: year-start/year-end trimming, gap split, reordering, duplicate
  and partial-overlap de-duplication, mismatch counting, corruption and
  foreign-stream detection, and the quality rules.

## Size

- Download (2026-12-20): 100 of 100 station-years fetched, none missing or
  invalid. The miniSEED totals 353,439,232 bytes, or 353,749,238 bytes with
  the listing and the license page.
- Realized output: 98 samples, 306,732,083 bytes (uint8, one byte per value).
  - Two station-years were rejected as under 90% complete: D50A (89.1%,
    22 segments) and J52A (89.4%, 26 segments). Both are listed in
    `filtered/<id>/ingest_stats.json`.
  - No station-year was rejected as degenerate.
  - Per sample: 2,868,005 to 3,153,600 values (median 3,153,594),
    completeness 0.909 to 1.0, and 15 to 48 distinct values (median 24).
  - The dominant value covers 13.6% to 38.4% of a sample, and the overall
    value range is 60-115 counts.
  - Overlap mismatches: 0. Segments total: 1,220. The median sample has 2
    segments. D51A, which has intermittent telemetry, has 878 segments
    (91.6% complete, 3,023 records of 512 bytes). It passes the ≥90% rule
    and keeps its gaps unfilled.

## Known questions

- Low-cardinality, slowly varying 8-bit telemetry could sit near other slow
  8-bit sensor families. The judgment is left to the Strict v2 gate.
- One could call SOH housekeeping. It is nonetheless a calibrated physical
  measurement (volts, with documented sensitivity), not a flag or an ID.
