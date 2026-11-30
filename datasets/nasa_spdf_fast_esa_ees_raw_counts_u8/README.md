# FAST ESA Electron Survey: Native 8-bit Count Codes per Sweep (32 angles x 96 energies), per Orbit, UInt8

This recipe collects native `CDF_UINT1` electron count codes from the FAST
(Fast Auroral SnapshoT Explorer, NASA SMEX, 1996-2009) Electrostatic Analyzer
electron survey. The source is the SPDF/CDAWeb Level-2 product
`fa_esa_l2_ees` (FAST SOC, `_v02` files, "Rev-2 2021-09-28"). Each sweep is a
32 angle-bin x 96 energy-step block of the onboard-compressed 8-bit counts.
One sample is one orbit file's kept sweeps. Sweeps are not all equal in
accumulation time: each orbit interleaves fast-survey sweeps of about 0.63 s
and slow-survey sweeps of about 2.5 s (see "Accumulation-time mix" below).

## Source

- Bucket: NASA GSFC HelioCloud,
  `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/fast/esa/l2/ees/YYYY/MM/fa_esa_l2_ees_<yyyyMMddHHmmss>_<orbit>_v02.cdf`.
  Access is anonymous HTTPS, not requester-pays. It mirrors SPDF/CDAWeb;
  `spdf.gsfc.nasa.gov` itself times out through the authoring proxy. The same
  host serves the accepted ISIS-2, ICON IVM and RBSP REPT recipes, which use
  other missions and instruments.
- The prefix holds 37,945 per-orbit files from 1996-08 to 2006-12, about
  752 GB in total, mean 19.8 MB per file. Every key is `v02`. ETags are either
  a single-part MD5 or a multipart MD5-of-MD5s over 8 MiB parts. All 20,696
  multipart part counts match `ceil(size / 8 MiB)`, so `download.sh` checks
  every file's ETag locally.
- File layout, checked per file: uncompressed CDF v3.6, IBMPC encoding,
  row-major.
  - `data` is `CDF_UINT1` with dims `[64,96]`, GZIP CVVRs of about 166
    records, and FILLVAL 255. Its CATDESC reads "Survey Electron Raw Counts
    data with dimensions (96, 64, NUM_DISTS)", which is the IDL column-major
    view.
  - Per-sweep scalars: `nbins`, `nenergy`, `mode_ind`, `data_quality`
    (`CDF_UINT1`), `valid` (`CDF_INT2`) and `time_delta` (`CDF_DOUBLE`,
    "Averaging time. (TIME_END - TIME_START)", seconds).

### Layout, confirmed in the probes

- In row-major storage a record is 64 rows x 96 columns, with energy fastest.
- `DEPEND_1 = energy_channel` (96) and `DEPEND_2 = pitch_angle_bin` (64)
  follow the IDL order.
- `energy_full` of a mode-2 sweep runs from about 33 keV (column 0) down to
  about 9 eV (column 95), halving every 8 columns. Its rows 32-63 are
  FILLVAL.
- In `data`, rows 32-63 are exactly zero in every `nbins = 32` sweep.

## Instrument modes and the selection

The authoring probes read the per-sweep variables of one file per year plus
2002-2003 transition files and found three configurations:

| mode_ind | nbins x nenergy | when |
|---|---|---|
| 0 | 32 x 48 | 1996 to about mid-2002, mixed within orbits with mode 1 |
| 1 | 64 x 48 | 1996 to about mid-2002 |
| 2 | 32 x 96 | from 2002-07 (seen on 2002-07-01) through 2006-12, the only mode seen |

Mixing these would mix three angle/energy lattices. So the recipe takes one
regime only: **mode_ind = 2, 32 x 96**, from files starting in
[2003-01-01, 2007-01-01). That window holds 14,176 orbits, a clean calendar
boundary safely after the transition. `discover.sh` (S3 ListObjectsV2
metadata only, run 2026-11-30) sorts them by start time. It takes indexes
`floor((2k+1)*14176/100)` for k = 0..49, which gives **50 orbits**:

- 25533 (2003-01-13) to 41589 (2006-12-17), 11-14 per year, about one every
  four weeks;
- 2.9-44.7 MB each, 1,099,335,488 bytes in total.

`sources.tsv` pins each key's size, ETag and LastModified. Its SHA-256 is
enforced by the scripts. The build still checks mode per sweep, so any
non-mode-2 sweep in a selected file is dropped and counted.

## What is emitted

The recipe emits one primary series, `fast_eesa_survey_mode2_count_codes_u8`,
with one sample per orbit file. Each sample has shape
`kept_sweeps x 32 x 96`, uint8, row-major: angle bin, then energy step,
energy fastest. A sweep is therefore 32 consecutive energy spectra, one per
anode angle bin.

- **The values are compressed telemetry codes, not decompressed counts.**
  FAST ESA compressed 16-bit counters to 8 bits onboard, quasi-logarithmically.
  An authoring probe compared `data` with the published float `eflux` in the
  same cells:
  - codes 0-15 equal counts exactly;
  - code 16 is about 16.5 counts, 20 about 24.5, 24 about 33.5, 32 about
    65.6, 40 about 97.7, 43 about 110, 48 about 132, 56 about 196 and 64
    about 265. These figures come from the acceptance judge's eflux-ratio
    probe on orbit 34062; the authoring probe agrees up to code 32.

  The code histogram also jumps in density at 16, 24 and 48. The code is
  monotone in counts, and the recipe does **not** decompress or widen it. This
  is the native representation stored in the L2 file (`UNITS = "Counts"`).
- **Value character in the probes.**
  - 2005-01-10 orbit: codes 0-199, 196 distinct values, 34% zeros.
  - 2003-12-25 orbit: codes 0-90, 91 distinct values, 22% zeros.

  Zeros are genuine no-count bins, mostly at high energy, and are kept.
- **Sweep policy, identical in build and verify:**
  - keep a sweep iff `valid == 1`, `mode_ind == 2`, `nbins == 32` and
    `nenergy == 96`;
  - drop it whole if its 32 x 96 block contains FILLVAL 255;
  - keep sweeps with nonzero `data_quality`, and count them;
  - treat any nonzero value in rows 32-63 as fatal.

  In the probes no sweep was invalid, other-mode or fill.
- **File skip rules:** a file yields no sample if it keeps fewer than 1,000
  values or if 90% or more of its kept values are 0. Skips are listed in
  `filtered/<id>/ingest_stats.json` and re-derived by `verify.sh`.
- **Index fields:** the required keys, plus `sample_shape`, `start`, `orbit`,
  `source_key`, `source_variable`, `source_records`, `kept_sweeps`,
  `dropped_invalid`, `dropped_other_mode`, `dropped_fill`,
  `kept_data_quality_nonzero`, `kept_sweeps_dt_lt_1p5s`,
  `kept_sweeps_dt_ge_1p5s`, `zero_fraction`, `distinct_values`, `min`, `max`
  and `sha256`.
- **Not emitted:** `eflux` (float32 calibrated energy flux), `pitch_angle`,
  `energy_full`, `domega`, `denergy_full`, time and geometry tables, burst
  (`eeb`) and ion (`ies`/`ieb`) products, and the 1996-2002 mode 0/1 sweeps.

Realized output (build of 2026-11-30, figures taken from
`index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`):

- 50 samples, 291,664,896 bytes (= values), no file skipped.
- 94,943 kept sweeps of 95,088 source records: 0 invalid, 3 other mode, 142
  dropped for value 255; 53 kept sweeps have nonzero `data_quality`.
- Per sample: 218-3,409 kept sweeps (median 2,033.5), 669,696-10,472,448
  bytes (median 6,246,912), zero fraction 0.0926-0.4163 (median 0.299),
  91-255 distinct codes, maximum code 90-254.
- Pooled code histogram: 0 = 29.0%, 1 = 9.55%, 2 = 6.45%, 3 = 4.86%, then a
  smooth decay to 6-68 occurrences per code over 201-254. 255 never occurs
  in the output.

### Accumulation-time mix

The product is titled "Electron Survey 0.625 s Data", but the files
interleave two accumulation times. The per-record `time_delta` of the kept
sweeps clusters at about 0.63 s (fast survey) and about 2.5 s (slow survey),
with nothing in between. The recipe emits all kept sweeps of both kinds,
interleaved in stored order. The sweep selection does not look at
`time_delta`; the variable is read only to count the two kinds. For
comparable flux, a 2.5 s sweep holds about 4x the counts of a 0.63 s sweep.

- Pooled over kept sweeps: 59,947 with `time_delta` < 1.5 s and 34,996 with
  `time_delta` >= 1.5 s (63.1% / 36.9%). The short group includes 2 kept
  sweeps whose `time_delta` is 0.0: record 0 of orbits 26448 and 28740, both
  `valid = 1` with `data_quality = 4`. They pass the unchanged sweep policy.
- Per sample, the short share runs from 0 to 0.84 (median 0.63). Five orbits
  are almost entirely slow survey: 26448 (1 short of 219), 26891 (0 of
  1,286), 27780 (0 of 1,307), 29073 (0 of 229) and 29390 (2 of 218).
  Examples of mostly fast survey: 34062 (1,845 of 2,615) and 41589 (2,498 of
  3,040).
- Per sample, the counts are in the index fields `kept_sweeps_dt_lt_1p5s`
  and `kept_sweeps_dt_ge_1p5s`. Their totals are in `ingest_stats.json`.
  `verify.sh` recomputes both from `time_delta` with its own reader and
  checks that they sum to `kept_sweeps`.

Caveat on value 255: the CDF declares FILLVAL 255, and the recipe drops any
sweep containing it. In practice 139 of the 142 such sweeps come from two
orbits (38981, 2006-04-29: 101; 40950, 2006-10-21: 38). There 255 occurs
next to codes of 252-254 in sweeps flagged `data_quality` 2 or 6, so it
behaves like the saturated top code of the compression rather than a gap
fill. One other sweep (orbit 31561) has a 1,024-value block of 255 with
otherwise low codes, which looks like a true telemetry fill. Dropping all of
them is the conservative policy: no value is reinterpreted. As a result the
most intense, saturated sweeps are under-represented, and kept sweeps still
reach code 254.

## Rights

- DataCite record of DOI 10.48322/0ydx-j139, "FAST Electrostatic Analyzer
  (ESA), Electron Survey 0.625 s Data" (publisher Space Physics Data
  Facility, creator J. P. McFadden): `rightsList` is "Creative Commons Zero
  v1.0 Universal", `rightsIdentifier` `cc0-1.0`.
- The record's URL is the SPASE record
  <https://spase-metadata.org/NASA/NumericalData/FAST/ESA/L2/Electron/Survey/PT0.625S>,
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
     renaming, it checks the size, the S3 ETag (computed locally) and the CDF
     v3 magic.
  5. Re-checks every ETag.
  6. Runs `fast_ees.py inventory`, which applies every identity and layout
     check and fully decodes `data` and the per-sweep variables of all 50
     files.

  Expected transfer is 1,099,335,488 bytes, plus about 0.4 MB of license
  pages.
- `build.sh`: runs the self-test, then `fast_ees.py build`, using local files
  only. It writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`.
  1. Re-derives every sample with its own minimal CDF walk, independent of
     `cdfrange.py`.
  2. Byte-compares every sample and recomputes every index field, including
     the short/long accumulation counts from `time_delta`, and checks the
     `ingest_stats.json` totals of those counts.
  3. Re-derives the skip decisions.
  4. Rejects fill-carrying, short, partial-sweep, low-diversity (fewer than 8
     distinct values), zero-dominated and duplicate samples.
  5. Requires all of 2003-2006 to be present and checks the manifest totals.
- `scripts/cdfrange.py`: the pure-stdlib CDF v3 reader of the accepted RBSP
  REPT recipe, copied unchanged. It handles nested VXRs, GZIP CVVRs and plain
  VVRs, and rejects other CDF versions or encodings explicitly.
- `scripts/selftest.py`: builds synthetic FAST-like CDFs (two-level VXR tree,
  GZIP and plain variants) containing invalid, mode-0, mode-1, fill and
  `data_quality` sweeps, with a `time_delta` that mixes short and long
  values, including exactly 1.5 s and 1.4999 s. It checks that the extractor
  and the independent verifier agree with the expected policy and
  accumulation counts. It also checks rejection of:
  - a nonzero value in rows 32-63;
  - big-endian encoding;
  - a wrong CATDESC;
  - wrong dims;
  - a `time_delta` whose MaxRec differs from `data`;
  - a corrupted gzip member.

  Finally it checks the single-part and multipart ETag helper.
- `discover.sh` / `scripts/discover.py`: regenerate `sources.tsv`. They are
  for authoring only and are not run by the download.

## Notes

- **Novelty.** `tools/autocollect/novelty.py` finds no space-plasma
  particle-count family at any width. Its only matches are the same-host SPDF
  recipes (ISIS-2 ionogram amplitude u8, ICON IVM ion drift f64, RBSP REPT
  electron flux f64) and spurious "fast" substrings. The nearest local
  families are calibrated float flux (RBSP REPT) and other 8-bit instrument
  rasters (ISIS-2 ionograms). Byte-level novelty is for `zlsim.py` to decide
  after the build.
- **Era.** The 2003-2006 data come from late in the mission. The 2005 probe
  shows a high-code tail (max 199), while the scout's 1997 file topped out
  at 166. Detector gain changes over the mission are not corrected; raw codes
  are what is collected.
- **Validation.** The extractor and the independent verifier were checked
  end to end on a real pinned file: orbit 29390, 2003-12-25, 2.87 MB, MD5 =
  ETag. They gave 218 sweeps and 669,696 identical bytes.
