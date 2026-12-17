# MSL Curiosity RAD Level-2: Mars-surface LET spectra and neutral-D histograms (float64)

Status: staging draft (repair cycle 1 done: exact-duplicate dedup added).
`sample_count` / `total_size_bytes` in `manifest.toml` are the realized values:
1,229 samples per series.

## What is collected

The Radiation Assessment Detector (RAD) on the Curiosity rover measures the
radiation field on the surface of Mars (Gale crater). NASA SPDF/CDAWeb
archives its Level-2 observation product `MSL_RAD_OBS-L2`
(DOI [10.48322/20qb-4e17](https://doi.org/10.48322/20qb-4e17)) as one CDF per
UTC day, `msl_rad_obs-l2_YYYYDDD_vNN.cdf`. Each day holds about 84 RAD observations,
nominally 16 minutes each (8 minutes at high count rates).

Two primary series. Each is one homogeneous float64 component and is never
interleaved:

| series | CDF variable | per record | meaning |
|---|---|---|---|
| `let_a1a2_f64` | `LET_A1A2` (CDF_DOUBLE [52]) | 52 LET bins, 0.153-1065 keV/um in Si | charged-particle LET spectrum, A1/A2 silicon detectors |
| `neutral_d_f64` | `HISTOGRAM_NEUTRAL_D` (CDF_DOUBLE [96]) | 96 energy bins, 0.216-819 MeV | neutral (neutron + gamma) deposited-energy histogram, CsI detector D |

The values are live-time-corrected counts: an integer count times a
per-observation factor (1.0448..., 1.0622710622710623, ...). About 50-58% of
LET values and 66-69% of D values are exact zeros. Every value is the stored
CDF_DOUBLE bit pattern, copied unchanged. In the probes almost no nonzero value
is float32-exact, and none is an integer, so the series are not widened.

One sample per series per day. Sample path:
`samples/<id>/<series>/<YYYYDDD>.f64`. Shape: kept observations x bins,
row-major with the bin index fastest.

Not emitted:
- `HISTOGRAM_NEUTRAL_E` (plastic detector E) and `HISTOGRAM_NEUTRAL_DE`. They are near-siblings of D.
- the dosimetry variables, `ALIVE_TIME`, the bin-energy axes, `FLAGGED_DATA`, `EPOCH` and the labels.

## Scope and selection (`discover.sh`, `scripts/discover.py`)

- Source: the HelioCloud bucket `gov-nasa-hdrl-data1`, prefix
  `spdf/cdaweb/data/aaa_planetary/msl/rad/cdf/obs-l2/`. It is anonymous and not requester-pays.
  On 2026-12-16 a ListObjectsV2 listing with continuation tokens returned 12,318 keys
  over 4,730 days.
- Versions: older re-processings sit beside the latest one. vNN is a per-day
  re-processing counter, not a calibration era. **The latest vNN of every day**
  (v01-v08) was uploaded in 2026-07. Every probed latest file carries the same
  generation:
  - Git_commit `ed59381fe34c8d9fb3cb9bc0bb743cfb1bb6af98`
  - `CDFwrite version:3.7.0`
  - Generation_date 2026-05-06/07, by BHE for SwRI

  This held across v01, v02, v03, v04, v05 and v08 files from 2014 to 2025. Older
  versions carry other commits (782ee1f6 from 2023, eb1f63be from 2025). For
  2020-001, the LET, D and FLAGGED_DATA bytes of v01, v02 and v03 are identical.
  Older versions are not used.
  `build.sh` drops any day whose generation differs.
- Window: **2015-274 to 2025-365**. Before 2015-273, RAD's on-board histogram
  configuration was different:
  - 8 of the 52 LET bins and 48 of the 96 neutral-D bins are FILLVAL;
  - the D energy grid is coarser (0.216, 0.256, 0.312 ... instead of 0.216, 0.236, 0.256 ...).

  2015-273 contains both configurations. 2015-274 is the first clean day; this
  was found by bisection over 20 probe files. 2026 is a partial year and is left out.
  The full build found that the old configuration came back briefly. The pinned
  days 2015-282, 285, 288, 291 and 294 have the coarse D grid with 48 of 96 D bins
  FILLVAL. The pinned-grid check drops them, and 2015-297 onward is clean again.
- Sampling: the window has 3,707 available days. Every third one is kept, which
  gives **1,236 days** and 156,482,390 download bytes (62.8-152.6 KB per file).
  The selection is spread evenly from late 2015 to 2025 (about 120 days per year)
  and covers the solar-cycle 24 minimum and the cycle-25 maximum.
- `sources.tsv` pins key, version, size, S3 ETag (single-part MD5; checked
  equal to the MD5 on 7 probe files) and LastModified. It is SHA-256-pinned in
  `download.sh`, `msl_rad.py` and `verify_samples.py`.

## Missing values and drops

- `FILLVAL` = -1e31. VALIDMIN = 0. VALIDMAX is 1e6 for LET and 1e7 for D.
- **Record level** (joint over both series, so they stay aligned): an
  observation is dropped if `FLAGGED_DATA` is non-empty. The upstream FIELDNAM
  reads "Flagged data should be removed for science". **Every** non-empty
  flag string is dropped. Full-build counts over the 1,236 pinned days
  (4,619 records in total):
  - `Cmds` 3,712: commanding; these are often truncated observations with 15-50% of normal counts;
  - `DAN` 768: the rover's DAN pulsed neutron generator was firing, which perturbs the neutral histogram;
  - `High Temp` 85: instrument over-temperature;
  - `DAN,Cmds` 52 and `Cmds,High Temp` 2: combined flags.

  Typical days lose 0-9 of about 85 observations this way. An observation is also
  dropped if any LET or D value is FILLVAL, NaN/inf, negative or above
  VALIDMAX. None were seen after 2015-274.
- **Exact upstream duplicates** (record level, joint, applied after the flag
  and invalid rules): a surviving record is dropped when an *earlier
  surviving* record of the same file has the same `EPOCH` (TT2000 int64) and
  byte-identical `LET_A1A2[52]` and `HISTOGRAM_NEUTRAL_D[96]` rows. The first
  occurrence is kept, and each record is compared with every earlier kept
  record, not only the previous one. Records that share an EPOCH but differ in
  data are distinct observations and are kept (e.g. 2016-154 records 58/59).
  Realized: 91 records dropped, on 2 days. 2022-229 loses 11 (91 -> 80 kept).
  2024-301 loses 80 (164 -> 84 kept). From record 5 on, that file writes
  each observation twice in a row (167 records, 81 exact copies; one copy
  belongs to a flagged record and is already dropped by the flag rule).
  2022-229 does the same for records 73-96. Index rows and `ingest_stats.json` carry
  `duplicate_records_dropped` per day.
- **Record order**: records keep their archived file order and are never
  sorted. The EPOCH sequence of 222 of the 1,229 emitted days' source files is
  not strictly increasing (216 with a backward step). Blocks of distinct
  observations appear out of time order or with overlapping time tags (e.g.
  2019-146, 2017-121, 2016-286). After the flag and duplicate drops, 165 emitted
  samples still contain a backward EPOCH step. The index field
  `nonmonotonic_epoch` marks them. They are kept as archived.
- **Day level**: no sample is written when the day has fewer than 20 kept
  observations after all record rules including deduplication, when any record's bin grid differs from the pinned grid (by
  SHA-256 of one record), or when the processing generation differs.
  `filtered/<id>/ingest_stats.json` lists every drop with its reason.
- Exact 0.0 is a real empty bin and is kept. No value is ever substituted or
  interpolated.

## Decode

`scripts/cdf3.py` is a pure-stdlib CDF v3 reader, copied in logic from the
accepted EMFISIS and GRACE-FO recipes. It walks CDR, GDR and the zVDR chain,
then the VXR tree (the VXRnext chain and nested VXRs) down to GZIP CVVR leaves
or raw VVR leaves. It checks that records are contiguous up to MaxRec+1 and that
each CVVR inflates to exactly the declared size. The files use the IBMPC data
encoding (6, little-endian), so the stored bytes are already little-endian
float64.

`scripts/selftest.py` builds synthetic IBMPC CDFs and runs before every
download, build and verify. The synthetic files have:
- a CVVR + VVR mix, a nested VXR, a VXRnext chain and a raw-VVR TT2000 EPOCH;
- the exact pinned grids, and FLAGGED_DATA set on some records;
- fill, NaN, negative and over-max values.

The self-test checks:
- byte-exact decoding and the record mask;
- the duplicate rule: an exact copy of an earlier kept record (adjacent or not)
  is dropped; a same-EPOCH record with different data is kept; a copy of a
  *flagged* (non-surviving) record is kept;
- the grid, generation and short-day drops;
- that the independent verify path agrees;
- that bad encoding, Data_version, UNITS, Logical_file_id, truncated CVVRs and truncated files are rejected.

## Scripts

- `download.sh`: runs the self-test, then fetches and checks the license
  evidence (the NASA license page and the DataCite JSON). It does a liveness
  check (one-byte range GET), then downloads the 1,236 files with
  `curl -C - --speed-limit 1024 --speed-time 120` into `.part` files. Each file
  needs a matching size, MD5 = ETag and the semantic CDF check (`msl_rad.py
  validate`) before it is renamed. Re-runs skip files that are already verified.
- `build.sh`: works from local files only. It runs `msl_rad.py build`, which
  writes the samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `verify_samples.py` re-derives every sample through a separate
  path (array-based decoding, its own copy of the constants and policy). It checks:
  - byte equality, and the same dropped days;
  - the duplicate rule, re-implemented independently: per-day
    `duplicate_records_dropped` against the index and `ingest_stats.json`, and an
    explicit check that no emitted sample holds two identical
    (EPOCH, LET row, D row) triples;
  - index fields, with min/max taken from the stored float64 values;
  - LET/D alignment;
  - non-degeneracy (at least 50 distinct values and under 95% zeros per sample);
  - median at least 1,000 values, the aggregate floor, the 1 GB cap and the manifest totals.

Index rows also carry `day`, `start_sol`, `sample_shape`, `source_key`,
`source_version`, `source_records`, `kept_records`,
`flagged_records_dropped`, `invalid_records_dropped`,
`duplicate_records_dropped`, `nonmonotonic_epoch`, `zero_fraction`,
`distinct_values` and `sha256`.

## Expected size

About 82 kept observations per day:
- LET: about 4,300 values (34 KB) per sample;
- D: about 7,900 values (63 KB) per sample;
- total: roughly 120 MB of primary float64 over about 2 x 1,236 samples.

## Realized output (repair cycle 1 rebuild)

- 1,229 samples per series. Of the 1,236 pinned days, 7 are dropped: 5 for the
  2015-282..294 grid excursion, and 2016-334 (19 kept records) and 2018-291
  (8 records) as short days. After deduplication the smallest emitted day
  keeps 36 records, so no day falls below 20 because of it.
- `let_a1a2_f64`: 41,684,032 bytes, 5,210,504 values.
- `neutral_d_f64`: 76,955,136 bytes, 9,619,392 values.
- Total primary output 118,639,168 bytes. Records dropped: 4,619 flagged,
  0 invalid, and 91 exact duplicates (2022-229: 11; 2024-301: 80).

## Novelty and breadth notes

- No MSL RAD recipe exists in `datasets/`, `staging/` or `attempts/dataset_status.tsv`.
  Other MSL families are ChemCam LIBS u16, SAM TLS i16 and CheMin u8. They are
  different instruments and widths.
- The driver's full-build Strict v2 comparison against the 64-bit library
  (before this dedup repair, which changes only 91 of ~70,000 records):
  - LET: nearest family `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`,
    fdist 0.287, d_bf 0.23, production gap -8.9%.
  - D: nearest family `cdaweb_mms1_hpca_brst_hplus_flux_f64`, fdist 0.257,
    d_bf 0.34, production gap -13.2%.
  - Both are rated STRONG, with no clone or sibling flags. The clone threshold is fdist below 0.15.
  - LET vs D (authoring probe, 16 days): fdist 0.43, d_bf 0.53. Not sibling clones.

## Rights

CC0-1.0:
- The DataCite record of this exact product lists rightsIdentifier `cc0-1.0`.
- The NASA Science Data license page states that data from NASA-led missions
  are licensed CC0.

The in-file `Rules_of_use` and `Acknowledgement` ask users to cite the data
and acknowledge PI D. Hassler (SwRI). They do not restrict use. See
`manifest.toml` `[license]` for the quotes.
