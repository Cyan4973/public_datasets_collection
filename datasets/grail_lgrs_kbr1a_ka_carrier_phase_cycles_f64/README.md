# GRAIL LGRS Level-1A One-Way Ka-Band Carrier Phase (KBR1A), 10 Hz, Float64

Raw one-way inter-satellite Ka-band phase of NASA's GRAIL lunar gravity
mission: each spacecraft's Lunar Gravity Ranging System (LGRS) measures the
received-minus-transmitted Ka-band carrier phase, in cycles, every 0.1 s. The
data come from the Level-1A **KBR1A** release-04 daily products on NASA PDS
Geosciences volume GRAIL_0101 (GRAIL-L-LGRS-3-CDR-V1.0); the format is
DPSIS Table 18. One sample is one published product, which covers one
spacecraft for one day (about 865,800 records).

- Source: <https://pds-geosciences.wustl.edu/grail/grail-l-lgrs-3-cdr-v1/grail_0101/level_1a/>
- Format doc: `grail_0101/document/dpsis.htm`, Table 18 "KBR1A Record Format"
- License: NASA-led mission data are CC0
  (<https://science.data.nasa.gov/about/license>: "Unless the data file is
  marked with a restrictive notice or license, data that is provided from a
  NASA-led mission ... are licensed as Creative Commons Zero."). No restrictive
  notice appears on the labels or the volume.

## Scope

The scope covers 30 spacecraft-days, 15 GRAIL-A and 15 GRAIL-B, alternating.
They sit at evenly spaced indices over the 197 KBR1A dates (2012-03-01 ..
2012-12-14): 14 days of the primary mission and 16 of the extended mission.
`discover.sh` documents the rule and produced `sources.tsv`. That file pins,
for each product, the served size, the published MD5 (from the volume manifest
`grail_0101_230316.md5`, itself SHA-256 pinned), the header and data record
counts, and the first and last time. The download is 2,000,986,954 bytes of
ASCII. The output is about 25.2 M float64 values (about 202 MB), roughly 10%
of the downloaded bytes. No leaner source exists: the PDS volume serves only
ASCII.

The first product (2012-03-01 A) and the last (2012-12-14 B) are partial days
as published.

## Record handling

- Each record holds: `sec usec sat channel antenna flags16 quality8 values...`.
  Flag digit 0 is the rightmost character. Product-flag digit 13 means Ka
  phase, digit 15 Ka SNR, and digit 12 a phase correction.
- **Kept** are records whose product flags are exactly `0010000000000000` or
  `1010000000000000`. In both cases the phase is field 7 (0-based). The SNR
  field (about 1% of rows) is ignored.
- **Excluded and counted** is any other flag pattern. The counts are kept per
  product and per pattern in the index (`excluded_by_flags`). Exclusions above
  1% of a product are fatal. The realized build excluded none (0 of
  25,223,300 records).
- Quality flags (phase break, cycle slip, corrupted polynomial, SNR < 450) do
  not remove records. Their per-digit counts go into the index.
- The values are not unwrapped, detrended or differenced. The series is a
  steep linear ramp of about ∓66,950 cycles per step with the range signal on
  top. It wraps by about ±99.93 M cycles every ~1,493 samples. GRAIL-A values
  are negative and GRAIL-B values positive.
- Gaps (absent epochs) are never filled. `gap_count`, `max_gap_s` and the
  first 50 gaps are indexed.
- Header quirk: the internal `FILENAME` line reads `..._03.asc` inside the
  `_04` file (the original product name). It is kept as published and not
  validated.

## Output

`samples/grail_lgrs_kbr1a_ka_carrier_phase_cycles_f64/kbr1a_ka_phase_cycles_f64/<date>_<a|b>.f64`
holds raw little-endian float64 values, and
`index/grail_lgrs_kbr1a_ka_carrier_phase_cycles_f64/samples.jsonl` has one row
per sample. Min and max are computed from the stored doubles. There is no
auxiliary series; time and gap information lives in the index.

Realized build (2026-12-23): 30 samples, 25,223,300 values, 201,786,400
bytes (median 865,800 values per sample). 252,233 records carried the
optional SNR field (ignored), 27 records carried quality-flag digit 7 (kept),
8 products have gaps (10 total: five single ~810-870 s gaps in
September/October and December, five shorter 10-100 s gaps in March/April), and there are
16,888 phase wraps. All samples are fully distinct and none of the values are
float32-representable.

## Relation to existing families

- `grail_lgrs_kbr1c_ka_band_ranging_f64` (accepted) covers Level-1B KBR1C
  from the same volume: the processed, filtered dual-one-way biased
  range/rate/acceleration at 2 s, extended mission only. This recipe takes a
  different product file: the per-spacecraft raw one-way phase at 10 Hz, with
  modular wraps, from both mission phases.
- `gracefo_l1a_lri_phasemeter_quadrant_phase_u64` is the nearest family in
  bytes. A Strict v2 pre-check on five 8 MB mid-file chunks
  (`/tmp` scratch, 2026-12-23) returned **STRONG**: nearest fdist 0.42
  (GRACE-FO LRI phase0 accumulator), no clone criteria met, best_bf 3.36 and
  production gap -15.2%.

## Scripts

- `discover.sh OUT [SCRATCH]` re-resolves `sources.tsv` (metadata only).
- `download.sh` fetches the MD5 manifest, the labels and the products, with
  resumable curl (`-C -`, stall-based limits) into `.part` files. It checks
  size and MD5, then runs `scripts/kbr1a.py check-asc` for semantic
  validation.
- `build.sh` runs `scripts/build_samples.py`, using local files only.
- `verify.sh` runs `scripts/verify_samples.py`. That script has its own
  reader, re-derives every sample byte for byte, re-checks the MD5s, the index
  and the manifest totals, and rejects degenerate, float32-representable or
  wrap-free samples.
