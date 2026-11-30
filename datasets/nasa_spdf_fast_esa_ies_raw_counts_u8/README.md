# FAST ESA Ion Survey: Native 8-bit Count Codes per Sweep (32 angles x 48 energies, mode 0), per Orbit, UInt8

This recipe collects native `CDF_UINT1` ion count codes from the FAST (Fast
Auroral SnapshoT Explorer, NASA SMEX, 1996-2009) Electrostatic Analyzer ion
survey (IESA). The source is the SPDF/CDAWeb Level-2 product `fa_esa_l2_ies`
(FAST SOC, `_v02` files, "Rev-2 2021-09-28"), DOI 10.48322/9t9w-1q28. Each
kept sweep is the 32 angle-bin x 48 energy-step active block of the onboard
compressed 8-bit counts. One sample is one orbit file's kept sweeps.

It is the ion sibling of the accepted electron recipe
`nasa_spdf_fast_esa_ees_raw_counts_u8`: a different analyzer (IESA vs EESA),
a different product with its own DOI and files (`ies/` vs `ees/` prefix), a
different sweep lattice (32 x 48 vs 32 x 96), and a different era (whole
mission vs 2003-2006). No file is shared.

## Source

- Bucket: NASA GSFC HelioCloud,
  `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/fast/esa/l2/ies/YYYY/MM/fa_esa_l2_ies_<yyyyMMddHHmmss>_<orbit>_v02.cdf`.
  Access is anonymous HTTPS, not requester-pays. It mirrors SPDF/CDAWeb;
  `spdf.gsfc.nasa.gov` itself times out through the authoring proxy.
- The prefix holds 45,383 per-orbit files from 1996-10 to 2009, 475.8 GB in
  total, mean 10.5 MB per file (listed 2026-11-30; per year 1,010-3,962
  files). Every key is `v02`. Every ETag is single-part, and ETag = MD5 was
  confirmed on two probe files, so `download.sh` checks each file's MD5.
- File layout, checked per file: uncompressed CDF v3, IBMPC encoding,
  row-major.
  - `data` is `CDF_UINT1` with dims `[64,96]`, GZIP CVVRs, FILLVAL 255,
    VALIDMAX 255, UNITS `Counts`. Its CATDESC reads "Survey Ion Raw Counts
    data with dimensions (96, 64, NUM_DISTS)", which is the IDL column-major
    view.
  - Per-sweep scalars: `nbins`, `nenergy`, `mode_ind`, `data_quality`
    (`CDF_UINT1`), `valid` (`CDF_INT2`) and `time_delta` (`CDF_DOUBLE`,
    seconds).
  - `data_quality` FIELDNAM: "Quality flag, 0 for good quality, add 2 for
    counter overflow overflow, add 4 for excess dead_time above 0.90" (sic).
    The 255 policy below relies on it, so the extractor requires that exact
    text.

## Sweep geometry and the selection

The authoring probe decoded 26 small orbit files, two per year (one in 1996
and in 2009), from 1996-10 to 2009-02. Every file holds `mode_ind = 0` sweeps
(`nbins = 32`, `nenergy = 48`). Many also interleave `mode_ind = 1` sweeps
(`nbins = 64`, `nenergy = 48`):

| file | records | mode 0 (32x48) | mode 1 (64x48) |
|---|---|---|---|
| 1996-10-22 | 444 | 96 | 348 |
| 1997-03-12 | 633 | 633 | 0 |
| 2000-03-13 | 718 | 358 | 360 |
| 2003-09-12 | 711 | 368 | 343 |
| 2006-03-28 | 882 | 264 | 618 |
| 2009-02-24 | 632 | 632 | 0 |

No other geometry was seen (the electron `mode_ind = 2` 32 x 96 layout does
not occur in the ion files). The recipe keeps **mode_ind = 0 only**, one
angle/energy lattice, across the whole mission. Mode 1 sweeps are a different
lattice (64 angle bins) and are dropped.

Layout inside a stored record (row-major 64 x 96, energy fastest): in every
mode-0 sweep of the 26 probe files, nonzero values occur only in rows 0-31 and
columns 0-47. The rest is zero padding. The recipe crops each kept record to
that block (1,536 bytes) and treats any nonzero padding byte as fatal.
Without the crop, padding would push zeros to about 87% of the bytes.
`energy_full` of a probed 2000 sweep runs from about 26.8 keV (column 0) to
4.6 eV (column 47), falling about 3.8x every 8 columns; columns 48-95 are
FILLVAL.

`discover.sh` (S3 ListObjectsV2 metadata only, run 2026-11-30) sorts all
45,383 keys by start time and takes indexes `floor((2k+1)*45383/160)`,
k = 0..79. That gives **80 orbits**:

- 00628 (1996-10-18) to 50912 (2009-03-25), 2-7 per calendar year, all 14
  years;
- 0.17-23.3 MB each, 861,557,721 bytes in total.

`sources.tsv` pins each key's size, ETag and LastModified. Its SHA-256 is
enforced by the scripts.

## What is emitted

The recipe emits one primary series, `fast_iesa_survey_mode0_count_codes_u8`,
with one sample per orbit file. Each sample has shape
`kept_sweeps x 32 x 48`, uint8, row-major: angle bin, then energy step,
energy fastest.

- **The values are compressed telemetry codes, not decompressed counts.**
  FAST ESA compressed its counters to 8 bits onboard, quasi-logarithmically.
  The electron recipe found that codes 0-15 equal counts exactly and larger
  codes stand for progressively wider count bins; the ion analyzer uses the
  same compression. The recipe does **not** decompress or widen the codes.
- **Sweep policy, identical in build and verify:**
  - keep a sweep iff `valid == 1`, `mode_ind == 0`, `nbins == 32` and
    `nenergy == 48`;
  - code 255 (see below): keep the sweep iff `data_quality & 2` (counter
    overflow) is set and no angle row of its 32 x 48 block is all 255;
    otherwise drop it whole as fill;
  - keep sweeps with other nonzero `data_quality` (dead-time flag 4), and
    count them;
  - treat any nonzero padding byte as fatal.
- **File skip rules:** a file yields no sample if it keeps fewer than 1,000
  values or if 90% or more of its kept values are 0. Skips are listed in
  `filtered/<id>/ingest_stats.json` and re-derived by `verify.sh`.
- **Index fields:** the required keys, plus `sample_shape`, `start`, `orbit`,
  `source_key`, `source_variable`, `source_records`, `kept_sweeps`,
  `dropped_invalid`, `dropped_other_mode`, `dropped_fill`,
  `kept_data_quality_nonzero`, `kept_overflow_sweeps`,
  `kept_sweeps_dt_lt_1p9s`, `kept_sweeps_dt_ge_1p9s`, `zero_fraction`,
  `distinct_values`, `overflow_values`, `min`, `max` and `sha256`.
- **Not emitted:** `eflux` (float32 calibrated energy flux), `pitch_angle`,
  `energy_full`, `domega`, `denergy_full`, time and geometry tables,
  mode-1 sweeps, burst (`ieb`) and electron (`ees`/`eeb`) products.

### Code 255: saturation, not fill

The CDF declares FILLVAL 255, but VALIDMAX is also 255, and 255 is the top
code of the 8-bit compression. In the 26 probe files:

- 1,253 mode-0 sweeps contain 255, and **every one** has `data_quality` bit 2
  ("counter overflow") set;
- no sweep is all 255, and no angle row is all 255;
- the 255 count sits atop a smooth tail of codes 240-254, for example
  2000-03-13: codes 240-254 each occur 122-192 times and 255 occurs 6,893
  times (1.25% of that sample);
- 255 clusters at a few adjacent low-energy cells (columns 41-47, angle rows
  0-5 in the 2000-03 orbit), the signature of an intense, narrow ion beam or
  ram population saturating the counter.

So 255 marks counter saturation: a real value, clipped. The electron recipe
dropped all 255-carrying sweeps. For ions that would delete most of some
orbits (351 of 358 mode-0 sweeps on 2000-03-13, 293 of 368 on 2003-09-12) and
bias the family toward quiet intervals. This recipe keeps 255 where the
instrument flags overflow and drops it as fill everywhere else. Per-sample
`overflow_values` and `kept_overflow_sweeps` are in the index.

### Zero share

The share of exact zeros is physics, not fill. Ion fluxes are sparse over
the 32 x 48 angle/energy cells, so many cells record zero counts. In the 26
probe files the cropped zero fraction ranged from 0.044 to 0.79 (median
about 0.44). None reached the 0.90 skip limit.

### Accumulation time

Kept sweeps mostly accumulate about 2.5 s. Some orbits (one 1997 probe file:
381 of 633) carry about 1.27 s sweeps. The per-sweep `time_delta` is read
only to count both kinds, split at 1.9 s
(`kept_sweeps_dt_lt_1p9s` / `kept_sweeps_dt_ge_1p9s`); it never selects.

## Realized output

- **78 samples, 92,482,560 bytes** (60,210 sweeps x 1,536 values), from
  the 80 pinned files. Samples are 10,752 B to 2,128,896 B (7 to 1,386
  sweeps).
- Years: all 14, 1996-2009 (2, 7, 6, 6, 7, 7, 7, 5, 6, 7, 6, 6, 4, 2
  samples per year).
- Sweeps over all 80 files (151,025 records): 60,210 kept, 90,553 dropped as
  other mode (mode_ind 1), 0 invalid, 262 dropped as fill.
- **Fill sweeps:** each of the 262 is entirely 255 (1,536 of 1,536 cells),
  even though its `data_quality` overflow bit is set. The all-255-row rule
  drops them. All the mode-0 sweeps of two orbits are like this: 28602
  (2003-10-16, 87 sweeps) and 46554 (2008-03-03, 162 sweeps). Both files
  keep 0 values and are skipped (`ingest_stats.json`). No partially-255
  sweep was dropped.
- **Overflow:** 6,557 kept sweeps carry 255, all with the overflow bit set.
  That is 63,302 values (0.068% of the output) in 41 samples.
  `kept_data_quality_nonzero` is also 6,557.
- Accumulation time: 59,680 kept sweeps at 1.9 s or more, 530 under 1.9 s.
- **Values:** zero share 0.423 overall (per sample 0.016-0.813, median
  0.432; the screener's estimate was about 0.50-0.57). Codes 0-15, which
  are exact counts, make up 88.2% of the values. Distinct values per
  sample: 87-256.

## Rights

- DataCite record of DOI 10.48322/9t9w-1q28, "FAST Electrostatic Analyzer
  (ESA), Ion Survey 0.625 s Data" (publisher Space Physics Data Facility,
  creator J. P. McFadden, 2023): `rightsList` is "Creative Commons Zero v1.0
  Universal", `rightsIdentifier` `cc0-1.0`.
- The record's URL is the SPASE record
  <https://spase-metadata.org/NASA/NumericalData/FAST/ESA/L2/Ion/Survey/PT0.625S>,
  which declares license `https://spdx.org/licenses/CC0-1.0.html`.
- NASA Science Data license page: data from NASA-led missions "are licensed
  as Creative Commons Zero". FAST was a NASA SMEX mission.
- The in-file `Rules_of_use` reads "Open Data for Scientific Use", which is
  not a restrictive notice.
- `download.sh` re-fetches all three pages and fails unless the CC0
  statements are still present.

## Scripts

- `download.sh`
  1. Runs the self-test.
  2. Fetches and checks the license evidence.
  3. Does a one-byte liveness GET.
  4. Fetches each pinned file whole into a `.part` file with
     `curl -C - --speed-limit 1024 --speed-time 120 --retry 10`. Before
     renaming, it checks the size, the S3 ETag (MD5, computed locally) and the
     CDF v3 magic.
  5. Re-checks every ETag.
  6. Runs `fast_ies.py inventory`, which applies every identity and layout
     check and fully decodes `data` and the per-sweep variables of all 80
     files.

  Expected transfer is 861,557,721 bytes, plus about 0.4 MB of license pages.
- `build.sh`: runs the self-test, then `fast_ies.py build`, using local files
  only. It writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`.
  1. Re-derives every sample with its own minimal CDF walk, independent of
     `cdfrange.py` and `fast_ies.py`.
  2. Byte-compares every sample and recomputes every index field and every
     `ingest_stats.json` total.
  3. Re-derives the skip decisions.
  4. Rejects short, partial-sweep, low-diversity (fewer than 8 distinct
     values), zero-dominated and duplicate samples, and 255 without flagged
     overflow sweeps.
  5. Requires at least 13 distinct calendar years and checks the manifest
     totals.
- `scripts/cdfrange.py`: the pure-stdlib CDF v3 reader of the accepted
  electron and RBSP REPT recipes, copied unchanged.
- `scripts/selftest.py`: builds synthetic FAST-like CDFs (two-level VXR
  tree, GZIP and plain variants) with invalid, mode-1, mode-2, unflagged-255,
  dead-time-only-255, overflow-flagged-255, all-255-row and dead-time sweeps,
  and `time_delta` values on both sides of 1.9 s (including exactly 1.9 and
  1.8999). It checks that the extractor and the independent verifier agree
  with the expected policy. It also checks rejection of:
  - a nonzero value in angle row 40 or in energy column 60;
  - big-endian encoding;
  - a wrong CATDESC or a changed `data_quality` FIELDNAM;
  - wrong dims;
  - a `time_delta` whose MaxRec differs from `data`;
  - a corrupted gzip member.

  Finally it checks the single-part and multipart ETag helper.
- `discover.sh` / `scripts/discover.py`: regenerate `sources.tsv`. They are
  for authoring only and are not run by the download.

## Notes

- **Validation before download.** The extractor and the independent verifier
  were run end to end (inventory, build, verify with patched pins) on the 26
  probe files: 17,550,336 bytes, identical output, all 14 years present.
- **Novelty.** The nearest local family is the electron recipe. The scout's
  read-only feature probe put the cropped ion blocks at distance 0.153 from
  it, nearest downstream `quickdraw_bitmap_u8` at 0.093. `zlsim.py gate`
  decides after the build.
- **Era.** Detector gain and mode-usage changes over 13 years are not
  corrected; raw codes are what is collected.
